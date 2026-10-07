from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from tests.migrations import conftest as migration_conftest
from tests.migrations.conftest import (
    _admin_url,
    _downgrade,
    _rows,
    _upgrade,
)


BASE_REVISION = "035_character_handle_slug"
ATTEMPT_REVISION = "036_chat_stream_attempt"


def _temporary_database_names(admin_url: str) -> set[str]:
    with psycopg.connect(admin_url) as connection:
        return {
            row[0]
            for row in connection.execute(
                "SELECT datname FROM pg_database "
                "WHERE datname LIKE 'rqc_test_api_%'"
            ).fetchall()
        }


def test_migration_db_cleans_up_when_pre_yield_setup_fails(monkeypatch):
    admin_url = _admin_url()
    owned_uuid = uuid4()
    owned_database = f"rqc_test_api_{owned_uuid.hex}"
    concurrent_database = f"rqc_test_api_concurrent_{uuid4().hex}"

    with psycopg.connect(admin_url, autocommit=True) as connection:
        connection.execute(
            sql.SQL("CREATE DATABASE {}").format(sql.Identifier(concurrent_database))
        )

    def fail_connection_parsing(_url: str):
        raise RuntimeError("injected pre-yield setup failure")

    monkeypatch.setattr(migration_conftest, "uuid4", lambda: owned_uuid)
    # Fixture 설정만 실패시킨다. 드라이버의 연결·정리 경로는 그대로 둔다.
    monkeypatch.setattr(migration_conftest, "psycopg", SimpleNamespace(
        connect=psycopg.connect,
        conninfo=SimpleNamespace(conninfo_to_dict=fail_connection_parsing),
    ))
    fixture_generator = migration_conftest.migration_db.__wrapped__(monkeypatch)

    try:
        try:
            with pytest.raises(RuntimeError, match="injected pre-yield setup failure"):
                next(fixture_generator)

            database_names = _temporary_database_names(admin_url)
            assert owned_database not in database_names
            assert concurrent_database in database_names
        finally:
            with psycopg.connect(admin_url, autocommit=True) as connection:
                connection.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                        sql.Identifier(owned_database)
                    )
                )

        assert concurrent_database in _temporary_database_names(admin_url)
    finally:
        with psycopg.connect(admin_url, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(concurrent_database)
                )
            )


def test_attempt_migration_is_the_single_expected_successor():
    migration = run_path(
        str(
            Path(__file__).parents[2]
            / "alembic/versions/036_chat_stream_attempt.py"
        )
    )

    assert migration["revision"] == ATTEMPT_REVISION
    assert migration["down_revision"] == BASE_REVISION


def test_attempt_migration_upgrade_and_downgrade_preserve_existing_turn(
    migration_db,
):
    _upgrade(BASE_REVISION)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        voice_id = connection.execute(
            "INSERT INTO voice (description) VALUES ('attempt voice') RETURNING id"
        ).fetchone()[0]
        character_id = connection.execute(
            "INSERT INTO character (voice_id, name, handle) "
            "VALUES (%s, 'Attempt', 'attempt-character') RETURNING id",
            (voice_id,),
        ).fetchone()[0]
        member_id = connection.execute(
            "INSERT INTO member (nickname) VALUES ('attempt-migration') RETURNING id"
        ).fetchone()[0]
        member_character_id = connection.execute(
            "INSERT INTO member_character (member_id, character_id) "
            "VALUES (%s, %s) RETURNING id",
            (member_id, character_id),
        ).fetchone()[0]
        room_id = connection.execute(
            "INSERT INTO chatting_room (member_character_id, member_id, character_id) "
            "VALUES (%s, %s, %s) RETURNING id",
            (member_character_id, member_id, character_id),
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO chat_stream_turn "
            "(id, member_id, character_id, chatting_room_id, client_message_id, "
            "user_message) VALUES "
            "('00000000-0000-0000-0000-000000000036', %s, %s, %s, "
            "'migration', 'hello')",
            (member_id, character_id, room_id),
        )

    _upgrade(ATTEMPT_REVISION)

    columns = {
        row["column_name"]: row
        for row in _rows(
            migration_db,
            "SELECT column_name, data_type, character_maximum_length, is_nullable, "
            "column_default FROM information_schema.columns "
            "WHERE table_name = 'chat_stream_turn' AND column_name IN "
            "('generation_attempt','execution_mode','failure_code','failure_retryable')",
        )
    }
    assert set(columns) == {
        "generation_attempt",
        "execution_mode",
        "failure_code",
        "failure_retryable",
    }
    assert columns["generation_attempt"] == {
        "column_name": "generation_attempt",
        "data_type": "integer",
        "character_maximum_length": None,
        "is_nullable": "NO",
        "column_default": "0",
    }
    assert columns["execution_mode"]["data_type"] == "character varying"
    assert columns["execution_mode"]["character_maximum_length"] == 16
    assert columns["failure_code"]["data_type"] == "character varying"
    assert columns["failure_code"]["character_maximum_length"] == 64
    assert columns["failure_retryable"]["data_type"] == "boolean"
    assert all(
        columns[name]["is_nullable"] == "YES"
        for name in ("execution_mode", "failure_code", "failure_retryable")
    )
    assert _rows(
        migration_db,
        "SELECT generation_attempt, execution_mode, failure_code, failure_retryable "
        "FROM chat_stream_turn WHERE client_message_id = 'migration'",
    ) == [
        {
            "generation_attempt": 0,
            "execution_mode": None,
            "failure_code": None,
            "failure_retryable": None,
        }
    ]

    constraints = {
        row["conname"]
        for row in _rows(
            migration_db,
            "SELECT conname FROM pg_constraint "
            "WHERE conrelid = 'chat_stream_turn'::regclass",
        )
    }
    assert {
        "ck_chat_stream_turn_generation_attempt",
        "ck_chat_stream_turn_execution_mode",
        "ck_chat_stream_turn_failure_pair",
    } <= constraints
    assert _rows(
        migration_db,
        "SELECT array_agg(attribute.attname ORDER BY key_column.ordinality) AS columns "
        "FROM pg_class table_class "
        "JOIN pg_index index_data ON index_data.indrelid = table_class.oid "
        "JOIN pg_class index_class ON index_class.oid = index_data.indexrelid "
        "JOIN LATERAL unnest(index_data.indkey) WITH ORDINALITY AS key_column(attnum, ordinality) "
        "ON true "
        "JOIN pg_attribute attribute ON attribute.attrelid = table_class.oid "
        "AND attribute.attnum = key_column.attnum "
        "WHERE table_class.relname = 'chat_stream_turn' "
        "AND index_class.relname = 'ix_chat_stream_turn_unfinished_mode' "
        "GROUP BY index_class.relname",
    ) == [{"columns": ["execution_mode", "status", "created_at", "id"]}]

    _downgrade(BASE_REVISION)

    assert _rows(
        migration_db,
        "SELECT id, client_message_id, user_message FROM chat_stream_turn "
        "WHERE client_message_id = 'migration'",
    ) == [
        {
            "id": "00000000-0000-0000-0000-000000000036",
            "client_message_id": "migration",
            "user_message": "hello",
        }
    ]
    assert _rows(
        migration_db,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'chat_stream_turn' AND column_name IN "
        "('generation_attempt','execution_mode','failure_code','failure_retryable')",
    ) == []
