from __future__ import annotations

from uuid import uuid4

import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade

BASE_REVISION = "076_lifecycle_completion_inbox"
PAIR_UNIQUE_REVISION = "077_chatting_room_pair_unique"


def _insert_room(connection, member_character_id: int, member_id: int, character_id: int) -> int:
    return connection.execute(
        "INSERT INTO chatting_room (member_character_id, member_id, character_id) "
        "VALUES (%s, %s, %s) RETURNING id",
        (member_character_id, member_id, character_id),
    ).fetchone()[0]


def _seed_pair(url: str, *, duplicates: bool) -> dict:
    """한 회원·캐릭터 쌍과, 선택적으로 중복 방 + 그 방을 가리키는 이력·턴을 넣는다."""
    with psycopg.connect(url, autocommit=True) as connection:
        character_id = connection.execute(
            "INSERT INTO character (voice_id, name, handle, character_uid) "
            "VALUES (%s, 'Pair Unique', %s, gen_random_uuid()) RETURNING id",
            (uuid4(), f"pair-unique-{uuid4().hex}"),
        ).fetchone()[0]
        member_id = connection.execute(
            "INSERT INTO member (nickname) VALUES (%s) RETURNING id",
            (f"pair-unique-{uuid4().hex}",),
        ).fetchone()[0]
        member_character_id = connection.execute(
            "INSERT INTO member_character (member_id, character_id) "
            "VALUES (%s, %s) RETURNING id",
            (member_id, character_id),
        ).fetchone()[0]
        survivor = _insert_room(connection, member_character_id, member_id, character_id)
        old_history = connection.execute(
            "INSERT INTO chatting_history "
            "(chatting_room_id, content, sender_type, message_type, created_at) "
            "VALUES (%s, 'survivor old', 'character', 'text', "
            "'2026-01-01T00:00:00Z') RETURNING id",
            (survivor,),
        ).fetchone()[0]
        result = {
            "member_id": member_id,
            "character_id": character_id,
            "survivor": survivor,
            "old_history": old_history,
            "duplicate": None,
            "latest_history": None,
            "turn_id": None,
        }
        if not duplicates:
            return result

        duplicate = _insert_room(connection, member_character_id, member_id, character_id)
        assert duplicate > survivor, "생존자는 최소 id 여야 한다"
        latest_history = connection.execute(
            "INSERT INTO chatting_history "
            "(chatting_room_id, content, sender_type, message_type, created_at) "
            "VALUES (%s, 'duplicate newer', 'character', 'text', "
            "'2026-02-01T00:00:00Z') RETURNING id",
            (duplicate,),
        ).fetchone()[0]
        connection.execute(
            "UPDATE chatting_room SET last_chatting_id = %s WHERE id = %s",
            (latest_history, duplicate),
        )
        turn_id = str(uuid4())
        connection.execute(
            "INSERT INTO chat_stream_turn "
            "(id, member_id, character_id, chatting_room_id, client_message_id, "
            "user_message, status) VALUES (%s, %s, %s, %s, %s, 'hi', 'completed')",
            (turn_id, member_id, character_id, duplicate, f"pair-unique-{uuid4().hex}"),
        )
        result.update(
            duplicate=duplicate, latest_history=latest_history, turn_id=turn_id
        )
        return result


def _constraint_count(url: str) -> int:
    return _rows(
        url,
        "SELECT count(*) AS n FROM pg_constraint "
        "WHERE conname = 'uq_chatting_room_member_character'",
    )[0]["n"]


def test_upgrade_merges_duplicate_rooms_into_the_lowest_id(migration_db):
    _upgrade(BASE_REVISION)
    seeded = _seed_pair(migration_db, duplicates=True)

    _upgrade(PAIR_UNIQUE_REVISION)

    survivor = seeded["survivor"]
    # 방은 하나만 남고, 생존자의 last_chatting_id 는 병합된 이력 중 최신을 가리킨다.
    assert _rows(
        migration_db,
        "SELECT id, last_chatting_id FROM chatting_room "
        f"WHERE member_id = {seeded['member_id']} AND character_id = {seeded['character_id']}",
    ) == [{"id": survivor, "last_chatting_id": seeded["latest_history"]}]
    # 이력과 턴이 모두 생존자로 재지정됐다 — 지워진 방을 가리키는 행이 없다.
    assert _rows(
        migration_db,
        "SELECT id, chatting_room_id FROM chatting_history ORDER BY id",
    ) == [
        {"id": seeded["old_history"], "chatting_room_id": survivor},
        {"id": seeded["latest_history"], "chatting_room_id": survivor},
    ]
    assert _rows(
        migration_db,
        "SELECT id, chatting_room_id FROM chat_stream_turn",
    ) == [{"id": seeded["turn_id"], "chatting_room_id": survivor}]
    assert _constraint_count(migration_db) == 1


def test_unique_constraint_rejects_a_duplicate_pair(migration_db):
    _upgrade(PAIR_UNIQUE_REVISION)
    seeded = _seed_pair(migration_db, duplicates=False)

    with psycopg.connect(migration_db, autocommit=True) as connection:
        member_character_id = connection.execute(
            "SELECT member_character_id FROM chatting_room WHERE id = %s",
            (seeded["survivor"],),
        ).fetchone()[0]
        with pytest.raises(psycopg.errors.UniqueViolation):
            _insert_room(
                connection,
                member_character_id,
                seeded["member_id"],
                seeded["character_id"],
            )


def test_upgrade_leaves_a_single_room_untouched(migration_db):
    _upgrade(BASE_REVISION)
    seeded = _seed_pair(migration_db, duplicates=False)

    _upgrade(PAIR_UNIQUE_REVISION)

    assert _rows(
        migration_db,
        "SELECT id, last_chatting_id FROM chatting_room",
    ) == [{"id": seeded["survivor"], "last_chatting_id": None}]
    assert _constraint_count(migration_db) == 1


def test_downgrade_drops_only_the_constraint(migration_db):
    _upgrade(PAIR_UNIQUE_REVISION)
    seeded = _seed_pair(migration_db, duplicates=False)

    _downgrade(BASE_REVISION)

    assert _constraint_count(migration_db) == 0
    # 병합으로 지운 방은 복원되지 않는다 — 여기서는 제약만 사라졌는지 본다.
    assert _rows(migration_db, "SELECT id FROM chatting_room") == [
        {"id": seeded["survivor"]}
    ]
