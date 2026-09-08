from __future__ import annotations

from uuid import uuid4

import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade

BASE_REVISION = "059_durable_call_finalization"
REFERENCES_REVISION = "060_chat_history_refs"


def _seed_chat_context(
    url: str,
    *,
    turn_status: str = "completed",
    user_message: str = "legacy user body",
    history_body: str | None = "legacy character body",
) -> tuple[int, str, int | None]:
    turn_id = str(uuid4())
    with psycopg.connect(url, autocommit=True) as connection:
        voice_id = connection.execute(
            "INSERT INTO voice (description) VALUES ('history reference migration') "
            "RETURNING id"
        ).fetchone()[0]
        character_id = connection.execute(
            "INSERT INTO character (voice_id, name, handle, character_uid) "
            "VALUES (%s, 'History Reference', %s, gen_random_uuid()) RETURNING id",
            (voice_id, f"history-reference-{uuid4().hex}"),
        ).fetchone()[0]
        member_id = connection.execute(
            "INSERT INTO member (nickname) VALUES (%s) RETURNING id",
            (f"history-reference-{uuid4().hex}",),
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
            "user_message, status) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                turn_id,
                member_id,
                character_id,
                room_id,
                f"migration-{uuid4().hex}",
                user_message,
                turn_status,
            ),
        )
        history_id = None
        if history_body is not None:
            history_id = connection.execute(
                "INSERT INTO chatting_history "
                "(chatting_room_id, content, sender_type, message_type) "
                "VALUES (%s, %s, 'character', 'text') RETURNING id",
                (room_id, history_body),
            ).fetchone()[0]
    return room_id, turn_id, history_id


def test_upgrade_preserves_legacy_bodies_ids_and_null_references(migration_db):
    _upgrade(BASE_REVISION)
    _, turn_id, history_id = _seed_chat_context(migration_db)

    _upgrade(REFERENCES_REVISION)

    assert _rows(
        migration_db,
        "SELECT id, user_message, user_message_fingerprint FROM chat_stream_turn",
    ) == [
        {
            "id": turn_id,
            "user_message": "legacy user body",
            "user_message_fingerprint": None,
        }
    ]
    assert _rows(
        migration_db,
        "SELECT id, content, chat_stream_turn_id, chat_segment_index "
        "FROM chatting_history",
    ) == [
        {
            "id": history_id,
            "content": "legacy character body",
            "chat_stream_turn_id": None,
            "chat_segment_index": None,
        }
    ]

    # Body-backed legacy history has no Chat-owned references and remains reversible.
    _downgrade(BASE_REVISION)
    assert _rows(
        migration_db,
        "SELECT id, content FROM chatting_history",
    ) == [{"id": history_id, "content": "legacy character body"}]


def test_reference_constraint_and_segment_identity_are_enforced(migration_db):
    _upgrade(REFERENCES_REVISION)
    room_id, turn_id, _ = _seed_chat_context(migration_db, history_body=None)

    invalid_rows = (
        (turn_id, None, None, "user", "text"),
        (None, 0, None, "character", "text"),
        (turn_id, -1, None, None, "text"),
        (turn_id, -1, None, "user", None),
        (turn_id, -1, None, "user", "photo"),
        (turn_id, -1, "must not be copied", "user", "text"),
        (turn_id, 0, None, "user", "text"),
        (turn_id, -1, None, "character", "text"),
    )
    with psycopg.connect(migration_db, autocommit=True) as connection:
        for stream_turn_id, segment_index, content, sender_type, message_type in invalid_rows:
            with pytest.raises(psycopg.errors.CheckViolation):
                connection.execute(
                    "INSERT INTO chatting_history "
                    "(chatting_room_id, chat_stream_turn_id, chat_segment_index, "
                    "content, sender_type, message_type) "
                    "VALUES (%s, %s, %s, %s, %s, %s)",
                    (
                        room_id,
                        stream_turn_id,
                        segment_index,
                        content,
                        sender_type,
                        message_type,
                    ),
                )

        connection.execute(
            "INSERT INTO chatting_history "
            "(chatting_room_id, chat_stream_turn_id, chat_segment_index, "
            "content, sender_type, message_type) "
            "VALUES (%s, %s, -1, NULL, 'user', 'text'), "
            "(%s, %s, 0, NULL, 'character', 'text')",
            (room_id, turn_id, room_id, turn_id),
        )
        with pytest.raises(psycopg.errors.UniqueViolation):
            connection.execute(
                "INSERT INTO chatting_history "
                "(chatting_room_id, chat_stream_turn_id, chat_segment_index, "
                "content, sender_type, message_type) "
                "VALUES (%s, %s, 0, NULL, 'character', 'text')",
                (room_id, turn_id),
            )


def test_downgrade_blocks_chat_owned_history_references(migration_db):
    _upgrade(REFERENCES_REVISION)
    room_id, turn_id, _ = _seed_chat_context(migration_db, history_body=None)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO chatting_history "
            "(chatting_room_id, chat_stream_turn_id, chat_segment_index, "
            "content, sender_type, message_type) "
            "VALUES (%s, %s, -1, NULL, 'user', 'text')",
            (room_id, turn_id),
        )

    with pytest.raises(RuntimeError, match="Chat-owned history references"):
        _downgrade(BASE_REVISION)


def test_downgrade_blocks_pending_and_failed_fingerprint_only_turns(migration_db):
    _upgrade(REFERENCES_REVISION)
    _, pending_id, _ = _seed_chat_context(
        migration_db, turn_status="pending", user_message="", history_body=None
    )
    _, failed_id, _ = _seed_chat_context(
        migration_db, turn_status="failed", user_message="", history_body=None
    )
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "UPDATE chat_stream_turn SET user_message_fingerprint = repeat('a', 64) "
            "WHERE id IN (%s, %s)",
            (pending_id, failed_id),
        )

    with pytest.raises(RuntimeError, match="fingerprint-only turns"):
        _downgrade(BASE_REVISION)

    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "UPDATE chat_stream_turn SET user_message_fingerprint = NULL WHERE id = %s",
            (pending_id,),
        )
    with pytest.raises(RuntimeError, match="fingerprint-only turns"):
        _downgrade(BASE_REVISION)

    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "UPDATE chat_stream_turn SET user_message_fingerprint = NULL WHERE id = %s",
            (failed_id,),
        )
    _downgrade(BASE_REVISION)


def test_empty_database_downgrades_cleanly(migration_db):
    _upgrade(REFERENCES_REVISION)

    _downgrade(BASE_REVISION)

    assert _rows(
        migration_db,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name IN ('chat_stream_turn', 'chatting_history') "
        "AND column_name IN "
        "('user_message_fingerprint', 'chat_stream_turn_id', 'chat_segment_index')",
    ) == []
