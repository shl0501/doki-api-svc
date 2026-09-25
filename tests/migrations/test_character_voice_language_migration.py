"""093 — character.voice_id(voice-svc UUID) 를 언어별 묶음(character_voice·character_voice_language)으로 옮긴다.

실 PostgreSQL 에서 092 → 093 → 092 을 돌려 백필 규칙(UUID 가 있는 캐릭터마다 묶음 + ko 행,
NULL 은 묶음도 NULL)과 모양 변화(타입·FK·인덱스·유일 제약·언어 CHECK), 그리고 downgrade 의
값 복구(ko 행의 UUID 가 돌아온다)를 고정한다.
"""

from __future__ import annotations

import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade

BEFORE = "092_consent_document_region"
AFTER = "093_character_voice_language"
VOICE_UUID = "61a12029-bc92-4753-97b5-1eb3c71b962c"
OTHER_UUID = "7c1f8f3e-2a6b-4d1c-9e5f-0b2a4c6d8e10"


def _seed_legacy(connection: psycopg.Connection) -> dict[str, int]:
    ids: dict[str, int] = {}
    for handle, voice_uuid in (
        ("mapped", VOICE_UUID),
        ("shared", VOICE_UUID),
        ("unmapped", None),
        (None, OTHER_UUID),
    ):
        key = handle or "nameless"
        ids[key] = connection.execute(
            "INSERT INTO character (voice_id, name, handle, character_uid) "
            "VALUES (%s, %s, %s, gen_random_uuid()) RETURNING id",
            (voice_uuid, key, handle),
        ).fetchone()[0]
    return ids


def _voice_column(database_url: str) -> dict:
    return _rows(
        database_url,
        "SELECT data_type, is_nullable FROM information_schema.columns "
        "WHERE table_name = 'character' AND column_name = 'voice_id'",
    )[0]


def _has_table(database_url: str, name: str) -> bool:
    return bool(
        _rows(
            database_url,
            f"SELECT 1 FROM information_schema.tables WHERE table_name = '{name}'",
        )
    )


def test_upgrade_moves_each_voice_uuid_into_a_ko_language_row(migration_db):
    _upgrade(BEFORE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        ids = _seed_legacy(connection)

    _upgrade(AFTER)

    column = _voice_column(migration_db)
    assert column["data_type"] == "bigint"
    assert column["is_nullable"] == "YES"
    assert _has_table(migration_db, "character_voice")
    assert _has_table(migration_db, "character_voice_language")

    rows = _rows(
        migration_db,
        "SELECT c.name AS character_name, v.name AS bundle_name, l.language, l.voice_id "
        "FROM character c "
        "LEFT JOIN character_voice v ON v.id = c.voice_id "
        "LEFT JOIN character_voice_language l ON l.character_voice_id = v.id "
        "ORDER BY c.id",
    )
    by_name = {row["character_name"]: row for row in rows}
    assert set(by_name) == set(ids)
    # UUID 가 있던 캐릭터마다 묶음 하나(이름 = handle)와 ko 행 하나.
    assert by_name["mapped"]["bundle_name"] == "mapped"
    assert by_name["mapped"]["language"] == "ko"
    assert str(by_name["mapped"]["voice_id"]) == VOICE_UUID
    # 같은 UUID 를 쓰던 캐릭터도 자기 묶음을 따로 갖는다(캐릭터당 묶음 하나).
    assert by_name["shared"]["bundle_name"] == "shared"
    assert str(by_name["shared"]["voice_id"]) == VOICE_UUID
    # handle 이 없으면 라벨은 `character-<id>` 다.
    assert by_name["nameless"]["bundle_name"] == f"character-{ids['nameless']}"
    assert str(by_name["nameless"]["voice_id"]) == OTHER_UUID
    # NULL 이던 캐릭터는 묶음도 NULL — 자막 폴백이 아니라 409 다(ADR-0025).
    assert by_name["unmapped"]["bundle_name"] is None
    assert by_name["unmapped"]["language"] is None
    assert len(rows) == 4
    assert _rows(migration_db, "SELECT count(*) AS n FROM character_voice")[0]["n"] == 3

    # 캐릭터 → 묶음 FK 와 인덱스, 묶음 × 언어 유일 제약.
    assert _rows(
        migration_db,
        "SELECT 1 FROM pg_constraint WHERE conrelid = 'character'::regclass AND contype = 'f' "
        "AND conname = 'fk_character_voice_id_character_voice'",
    )
    assert _rows(
        migration_db,
        "SELECT 1 FROM pg_indexes WHERE tablename = 'character' AND indexname = 'ix_character_voice_id'",
    )
    assert _rows(
        migration_db,
        "SELECT 1 FROM pg_constraint WHERE conrelid = 'character_voice_language'::regclass "
        "AND conname = 'uq_character_voice_language'",
    )


def test_language_rows_are_unique_per_bundle_and_follow_the_tag_grammar(migration_db):
    _upgrade(AFTER)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        bundle_id = connection.execute(
            "INSERT INTO character_voice (name) VALUES ('b') RETURNING id"
        ).fetchone()[0]
        connection.execute(
            "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
            "VALUES (%s, 'ko', %s)",
            (bundle_id, VOICE_UUID),
        )
        with pytest.raises(psycopg.errors.UniqueViolation):
            connection.execute(
                "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
                "VALUES (%s, 'ko', %s)",
                (bundle_id, OTHER_UUID),
            )
        with pytest.raises(psycopg.errors.CheckViolation):
            connection.execute(
                "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
                "VALUES (%s, 'ko-KR-x-toolong', %s)",
                (bundle_id, OTHER_UUID),
            )
        # 묶음을 지우면 언어 행도 따라 지워진다. 캐릭터가 가리키는 묶음은 못 지운다.
        character_id = connection.execute(
            "INSERT INTO character (voice_id, name, handle, character_uid) "
            "VALUES (%s, 'c', 'c', gen_random_uuid()) RETURNING id",
            (bundle_id,),
        ).fetchone()[0]
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            connection.execute("DELETE FROM character_voice WHERE id = %s", (bundle_id,))
        connection.execute("DELETE FROM character WHERE id = %s", (character_id,))
        connection.execute("DELETE FROM character_voice WHERE id = %s", (bundle_id,))
    assert _rows(migration_db, "SELECT count(*) AS n FROM character_voice_language")[0]["n"] == 0


def test_downgrade_restores_the_uuid_column_from_the_ko_rows(migration_db):
    _upgrade(BEFORE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        _seed_legacy(connection)
    _upgrade(AFTER)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        # ko 외 언어 행은 downgrade 에서 사라진다 — 되돌릴 자리가 없다.
        connection.execute(
            "INSERT INTO character_voice_language (character_voice_id, language, voice_id) "
            "SELECT id, 'en', %s FROM character_voice WHERE name = 'mapped'",
            (OTHER_UUID,),
        )

    _downgrade(BEFORE)

    column = _voice_column(migration_db)
    assert column["data_type"] == "uuid"
    assert column["is_nullable"] == "YES"
    assert not _has_table(migration_db, "character_voice")
    assert not _has_table(migration_db, "character_voice_language")
    by_name = {
        row["name"]: row["voice_id"]
        for row in _rows(migration_db, "SELECT name, voice_id FROM character")
    }
    assert str(by_name["mapped"]) == VOICE_UUID
    assert str(by_name["shared"]) == VOICE_UUID
    assert str(by_name["nameless"]) == OTHER_UUID
    assert by_name["unmapped"] is None
