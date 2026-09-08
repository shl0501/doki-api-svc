"""060 — voice 표를 지우고 character.voice_id 가 voice-svc Voice UUID 를 직접 든다.

실 PostgreSQL 에서 059 → 060 → 059 를 돌려 백필 규칙(UUID 모양만 옮기고 나머지는 NULL)과
모양 변화(표 삭제·타입·nullable·인덱스)를 고정한다.
"""

from __future__ import annotations

import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade

BEFORE = "059_durable_call_finalization"
AFTER = "060_character_voice_uuid"
VOICE_UUID = "61a12029-bc92-4753-97b5-1eb3c71b962c"


def _seed_legacy(connection: psycopg.Connection) -> dict[str, int]:
    ids: dict[str, int] = {}
    for handle, voice_set in (
        ("mapped", VOICE_UUID),
        ("unmapped", None),
        ("garbage", "not-a-uuid"),
    ):
        voice_id = connection.execute(
            "INSERT INTO voice (description, voice_set) VALUES (%s, %s) RETURNING id",
            (f"{handle} voice", voice_set),
        ).fetchone()[0]
        ids[handle] = connection.execute(
            "INSERT INTO character (voice_id, name, handle, character_uid) "
            "VALUES (%s, %s, %s, gen_random_uuid()) RETURNING id",
            (voice_id, handle, handle),
        ).fetchone()[0]
    return ids


def _voice_column(database_url: str) -> dict:
    return _rows(
        database_url,
        "SELECT data_type, is_nullable FROM information_schema.columns "
        "WHERE table_name = 'character' AND column_name = 'voice_id'",
    )[0]


def _has_voice_table(database_url: str) -> bool:
    return bool(
        _rows(
            database_url,
            "SELECT 1 FROM information_schema.tables WHERE table_name = 'voice'",
        )
    )


def test_upgrade_moves_the_voice_uuid_onto_character_and_drops_the_voice_table(migration_db):
    _upgrade(BEFORE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        ids = _seed_legacy(connection)

    _upgrade(AFTER)

    by_handle = {
        row["handle"]: row["voice_id"]
        for row in _rows(migration_db, "SELECT handle, voice_id FROM character")
    }
    # UUID 모양인 값만 옮긴다. 없거나 깨진 값은 NULL(자막 폴백)이다.
    assert str(by_handle["mapped"]) == VOICE_UUID
    assert by_handle["unmapped"] is None
    assert by_handle["garbage"] is None
    assert set(by_handle) == set(ids)

    column = _voice_column(migration_db)
    assert column["data_type"] == "uuid"
    assert column["is_nullable"] == "YES"
    assert not _has_voice_table(migration_db)
    assert not _rows(
        migration_db,
        "SELECT 1 FROM pg_indexes WHERE tablename = 'character' AND indexname = 'ix_character_voice_id'",
    )
    # voice-svc 는 다른 DB 다 — FK 가 남아 있으면 안 된다.
    assert not _rows(
        migration_db,
        "SELECT 1 FROM pg_constraint WHERE conrelid = 'character'::regclass AND contype = 'f' "
        "AND conname LIKE '%voice%'",
    )


def test_downgrade_restores_the_shape_but_not_the_values(migration_db):
    _upgrade(BEFORE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        _seed_legacy(connection)
    _upgrade(AFTER)

    _downgrade(BEFORE)

    assert _has_voice_table(migration_db)
    column = _voice_column(migration_db)
    assert column["data_type"] == "bigint"
    # 001 은 NOT NULL 이었지만 채울 값이 없어 nullable 로 되살린다.
    assert column["is_nullable"] == "YES"
    assert all(
        row["voice_id"] is None
        for row in _rows(migration_db, "SELECT voice_id FROM character")
    )
