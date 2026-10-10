"""135 — 내린 캐릭터(유이·정다은)를 `character.hidden_ids` 에 더한다."""

import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade

BASE = "134_profile_card_tags"
REVISION = "135_hide_retired_on_web"
KEY = "character.hidden_ids"


def _value(url: str) -> str:
    return _rows(url, f"SELECT value FROM app_config WHERE key = '{KEY}'")[0]["value"]


def _set(url: str, value: str) -> None:
    with psycopg.connect(url, autocommit=True) as c:
        c.execute("UPDATE app_config SET value = %s WHERE key = %s", (value, KEY))


def _characters(url: str) -> None:
    with psycopg.connect(url, autocommit=True) as c:
        for cid, handle in ((3, "yui"), (7, "daeun"), (10, "kang-harin"), (12, "yoon-seorin")):
            c.execute(
                "INSERT INTO character(id,name,handle,character_uid,is_active) "
                f"VALUES ({cid},'{handle}','{handle}',gen_random_uuid(),false)"
            )


def test_upgrade_adds_retired_ids_keeping_existing_and_rolls_back(migration_db):
    _upgrade(BASE)
    _characters(migration_db)
    _set(migration_db, "1")

    _upgrade(REVISION)
    assert _value(migration_db) == "1,3,7"
    # 캐릭터 행은 건드리지 않는다 — 새 캐릭터는 감춤 목록에 들지 않는다.
    assert {r["is_active"] for r in _rows(migration_db, "SELECT is_active FROM character")} == {False}

    _downgrade(BASE)
    assert _value(migration_db) == "1"


def test_upgrade_is_a_no_op_without_those_characters(migration_db):
    _upgrade(BASE)
    _set(migration_db, "1")

    _upgrade(REVISION)

    assert _value(migration_db) == "1"


def test_upgrade_does_not_duplicate_ids_already_hidden(migration_db):
    _upgrade(BASE)
    _characters(migration_db)
    _set(migration_db, "7, 1")

    _upgrade(REVISION)

    assert _value(migration_db) == "1,3,7"
