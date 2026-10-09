"""133 — 프로필 카드 `tags` 컬럼과 CHECK, 되돌리기."""

import json

import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade

BEFORE = "133_register_yoon_seorin"
TAGS = "134_profile_card_tags"


def _character(connection) -> None:
    connection.execute(
        "INSERT INTO character(id,name,handle,character_uid) VALUES (990,'m','m-990',gen_random_uuid())"
    )


def _card(connection, locale, tags):
    connection.execute(
        "INSERT INTO character_profile_card (character_id, locale, tags) VALUES (990, %s, %s::jsonb)",
        (locale, None if tags is None else json.dumps(tags, ensure_ascii=False)),
    )


def test_upgrade_adds_nullable_tags_and_keeps_existing_cards(migration_db):
    _upgrade(BEFORE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        _character(connection)
        connection.execute(
            "INSERT INTO character_profile_card (character_id, locale, mbti) VALUES (990, 'ko', 'ISFP')"
        )

    _upgrade(TAGS)

    assert _rows(migration_db, "SELECT locale, mbti, tags FROM character_profile_card") == [
        {"locale": "ko", "mbti": "ISFP", "tags": None}
    ]
    column = _rows(
        migration_db,
        "SELECT data_type, is_nullable FROM information_schema.columns "
        "WHERE table_name = 'character_profile_card' AND column_name = 'tags'",
    )
    assert column == [{"data_type": "jsonb", "is_nullable": "YES"}]
    assert _rows(migration_db, "SELECT version_num FROM alembic_version") == [{"version_num": TAGS}]


@pytest.mark.parametrize("tags", [
    ["다정함", "필름카메라", "야구직관", "뮤지컬덕후"],
    ["baseball fan", "癒し系", "बेसबॉल फ़ैन"],
    ["가나다라마바사아자차카타"],  # 12자
    [],
    None,
])
def test_check_accepts_up_to_four_short_tags(migration_db, tags):
    _upgrade(TAGS)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        _character(connection)
        _card(connection, "ko", tags)


@pytest.mark.parametrize("tags", [
    ["하나", "둘", "셋", "넷", "다섯"],
    [""],
    ["   "],
    ["#다정함"],
    ["가나다라마바사아자차카타파"],  # 13자
    [1],
    "다정함",
    {"tag": "다정함"},
])
def test_check_rejects_bad_tags(migration_db, tags):
    _upgrade(TAGS)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        _character(connection)
        with pytest.raises(psycopg.errors.CheckViolation):
            _card(connection, "ko", tags)


def test_downgrade_drops_tags_and_check_but_keeps_cards(migration_db):
    _upgrade(TAGS)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        _character(connection)
        _card(connection, "ko", ["다정함"])

    _downgrade(BEFORE)

    assert _rows(migration_db, "SELECT locale FROM character_profile_card") == [{"locale": "ko"}]
    assert _rows(
        migration_db,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_name = 'character_profile_card' AND column_name = 'tags'",
    ) == []
    assert _rows(
        migration_db,
        "SELECT conname FROM pg_constraint WHERE conname = 'ck_character_profile_card_tags'",
    ) == []

    _upgrade(TAGS)  # 다시 올려도 깨지지 않는다
