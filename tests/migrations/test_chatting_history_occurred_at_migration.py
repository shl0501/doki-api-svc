from __future__ import annotations

from datetime import datetime, timezone

import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE_REVISION = "046_opening_audio"
OCCURRENCE_REVISION = "047_chatting_history_occurred_at"


def _insert_existing_history(url: str) -> tuple[int, datetime]:
    created_at = datetime(2026, 9, 4, 8, 30, tzinfo=timezone.utc)
    with psycopg.connect(url, autocommit=True) as connection:
        voice_id = connection.execute(
            "INSERT INTO voice (description) VALUES ('occurrence migration') RETURNING id"
        ).fetchone()[0]
        character_id = connection.execute(
            "INSERT INTO character (voice_id, name, handle, character_uid) "
            "VALUES (%s, 'Occurrence', 'occurrence-migration', gen_random_uuid()) "
            "RETURNING id",
            (voice_id,),
        ).fetchone()[0]
        member_id = connection.execute(
            "INSERT INTO member (nickname) VALUES ('occurrence-migration') RETURNING id"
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
        history_id = connection.execute(
            "INSERT INTO chatting_history "
            "(chatting_room_id, content, sender_type, message_type, created_at) "
            "VALUES (%s, 'legacy turn', 'user', 'text', %s) RETURNING id",
            (room_id, created_at),
        ).fetchone()[0]
    return history_id, created_at


def test_upgrade_backfills_existing_history_occurrence(migration_db):
    _upgrade(BASE_REVISION)
    history_id, created_at = _insert_existing_history(migration_db)

    _upgrade(OCCURRENCE_REVISION)

    assert _rows(
        migration_db,
        "SELECT occurred_at FROM chatting_history WHERE id = %s" % history_id,
    ) == [{"occurred_at": created_at}]


def test_upgrade_creates_logical_timeline_index(migration_db):
    _upgrade(BASE_REVISION)

    _upgrade(OCCURRENCE_REVISION)

    indexes = _rows(
        migration_db,
        "SELECT indexname, indexdef FROM pg_indexes "
        "WHERE tablename = 'chatting_history' "
        "AND indexname = 'ix_chatting_history_room_occurred_id'",
    )
    assert len(indexes) == 1
    assert indexes[0]["indexname"] == "ix_chatting_history_room_occurred_id"
    assert indexes[0]["indexdef"].endswith(
        "(chatting_room_id, occurred_at, id)"
    )


def test_downgrade_removes_history_occurrence(migration_db):
    _upgrade(OCCURRENCE_REVISION)

    _downgrade(BASE_REVISION)

    assert _rows(
        migration_db,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'chatting_history' AND column_name = 'occurred_at'",
    ) == []
    assert _rows(
        migration_db,
        "SELECT indexname FROM pg_indexes WHERE tablename = 'chatting_history' "
        "AND indexname = 'ix_chatting_history_room_occurred_id'",
    ) == []
