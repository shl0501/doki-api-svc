import json

import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "175_shorts_play_first_on"
REVISION = "176_locale_zh_hk"


def _categories(url: str) -> list[dict]:
    rows = _rows(url, "SELECT value FROM app_config WHERE key = 'action.categories'")
    return json.loads(rows[0]["value"])


def _check(url: str, name: str) -> str:
    rows = _rows(url, f"SELECT pg_get_constraintdef(oid) AS d FROM pg_constraint WHERE conname = '{name}'")
    return rows[0]["d"]


def test_upgrade_opens_cantonese_and_downgrade_closes_it(migration_db):
    _upgrade(REVISION)
    assert "zh-HK" in _check(migration_db, "ck_member_preferred_locale")
    assert "yue" in _check(migration_db, "ck_character_profile_card_locale")
    assert "yue" in _check(migration_db, "ck_stage_intro_panel_locale")
    titles = {item["id"]: item["title"].get("yue") for item in _categories(migration_db)}
    assert titles == {"aegyo": "可愛", "touch": "互動", "allure": "魅力", "private": "特別"}

    _downgrade(BASE)
    assert "zh-HK" not in _check(migration_db, "ck_member_preferred_locale")
    assert "yue" not in _check(migration_db, "ck_stage_intro_panel_locale")
    assert all("yue" not in item["title"] for item in _categories(migration_db))


def test_upgrade_keeps_operator_text_and_downgrade_removes_only_ours(migration_db):
    _upgrade(BASE)
    edited = [
        {"id": "aegyo", "title": {"ko": "애교", "yue": "撒嬌"}, "description": {"ko": "설명"}},
        {"id": "custom", "title": {"ko": "새 탭"}},
    ]
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "UPDATE app_config SET value = %s WHERE key = 'action.categories'",
            (json.dumps(edited, ensure_ascii=False),),
        )

    _upgrade(REVISION)
    upgraded = _categories(migration_db)
    assert upgraded[0]["title"]["yue"] == "撒嬌"
    assert upgraded[0]["description"]["yue"] == "輕鬆可愛嘅反應。"
    assert "yue" not in upgraded[1]["title"]

    _downgrade(BASE)
    restored = _categories(migration_db)
    assert restored[0]["title"]["yue"] == "撒嬌"
    assert "yue" not in restored[0]["description"]
