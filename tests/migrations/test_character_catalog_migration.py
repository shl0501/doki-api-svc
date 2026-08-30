from __future__ import annotations

import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE_REVISION = "037_chat_stream_operation"
CATALOG_REVISION = "038_character_catalog"


def test_upgrade_creates_the_final_character_catalog_schema(migration_db):
    _upgrade(CATALOG_REVISION)

    columns = _rows(
        migration_db,
        "SELECT table_name, column_name, data_type, is_nullable "
        "FROM information_schema.columns "
        "WHERE table_name IN ('character', 'character_chapter') "
        "AND column_name IN ('character_uid', 'id', 'chapter_uid', 'character_id', "
        "'number', 'chat_chapter_id', 'title', 'goal', 'turn_limit', "
        "'chat_chapter_revision', 'synced_at')",
    )
    by_column = {(row["table_name"], row["column_name"]): row for row in columns}
    assert by_column[("character", "character_uid")]["data_type"] == "uuid"
    assert by_column[("character", "character_uid")]["is_nullable"] == "NO"
    assert by_column[("character_chapter", "chapter_uid")]["data_type"] == "uuid"
    assert by_column[("character_chapter", "chapter_uid")]["is_nullable"] == "NO"
    assert by_column[("character_chapter", "character_id")]["is_nullable"] == "NO"
    assert by_column[("character_chapter", "number")]["is_nullable"] == "NO"
    for nullable in (
        "chat_chapter_id",
        "title",
        "goal",
        "turn_limit",
        "chat_chapter_revision",
        "synced_at",
    ):
        assert by_column[("character_chapter", nullable)]["is_nullable"] == "YES"

    constraints = {
        row["conname"]: row
        for row in _rows(
            migration_db,
            "SELECT conname, contype, pg_get_constraintdef(oid) AS definition "
            "FROM pg_constraint WHERE conname LIKE 'uq_character%' "
            "OR conname LIKE 'ck_character_chapter%' "
            "OR conname = 'character_chapter_character_id_fkey'",
        )
    }
    assert {
        "uq_character_uid",
        "uq_character_chapter_uid",
        "uq_character_chapter_number",
        "uq_character_chapter_chat_id",
        "ck_character_chapter_number",
        "ck_character_chapter_turn_limit",
        "character_chapter_character_id_fkey",
    } <= constraints.keys()
    assert "ON DELETE CASCADE" in constraints["character_chapter_character_id_fkey"][
        "definition"
    ]


def test_catalog_constraints_reject_invalid_rows_and_cascade(migration_db):
    _upgrade(CATALOG_REVISION)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        voice_id = connection.execute(
            "INSERT INTO voice (description) VALUES ('catalog test') RETURNING id"
        ).fetchone()[0]
        character_id = connection.execute(
            "INSERT INTO character (voice_id, name, character_uid) "
            "VALUES (%s, 'catalog test', gen_random_uuid()) RETURNING id",
            (voice_id,),
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO character_chapter "
            "(chapter_uid, character_id, number) VALUES (gen_random_uuid(), %s, 1)",
            (character_id,),
        )
        with pytest.raises(psycopg.errors.UniqueViolation):
            connection.execute(
                "INSERT INTO character_chapter "
                "(chapter_uid, character_id, number) VALUES (gen_random_uuid(), %s, 1)",
                (character_id,),
            )
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute(
                "INSERT INTO character_chapter "
                "(chapter_uid, character_id, number, turn_limit) "
                "VALUES (gen_random_uuid(), %s, 2, 0)",
                (character_id,),
            )
        connection.execute("DELETE FROM character WHERE id = %s", (character_id,))

    assert _rows(migration_db, "SELECT * FROM character_chapter") == []


def test_downgrade_removes_only_the_catalog_schema(migration_db):
    _upgrade(CATALOG_REVISION)
    _downgrade(BASE_REVISION)

    assert _rows(
        migration_db,
        "SELECT to_regclass('public.character_chapter') AS table_name",
    )[0]["table_name"] is None
    assert _rows(
        migration_db,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'character' AND column_name = 'character_uid'",
    ) == []
