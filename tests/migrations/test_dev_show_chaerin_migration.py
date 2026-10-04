import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


def _seed(db):
    with psycopg.connect(db) as c:
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (8,'서지안','seo-jian',gen_random_uuid())")
    _upgrade("110_clip_pick_guide")  # 109 가 윤채린을 내린 채로 넣는다


def test_dev_shows_chaerin_but_keeps_call_and_chat_off(migration_db, monkeypatch):
    _upgrade("108_character_profile_card")
    _seed(migration_db)
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.dev.dokilabs.com")
    _upgrade("111_dev_show_yoon_chaerin")
    row = _rows(migration_db, "SELECT is_active, call_enabled, chat_enabled FROM character WHERE handle='yoon-chaerin'")
    assert row == [{"is_active": True, "call_enabled": False, "chat_enabled": False}]
    _downgrade("110_clip_pick_guide")
    assert _rows(migration_db, "SELECT is_active FROM character WHERE handle='yoon-chaerin'") == [{"is_active": False}]


def test_other_environments_are_untouched(migration_db, monkeypatch):
    _upgrade("108_character_profile_card")
    _seed(migration_db)
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.dokilabs.com")
    _upgrade("111_dev_show_yoon_chaerin")
    assert _rows(migration_db, "SELECT is_active FROM character WHERE handle='yoon-chaerin'") == [{"is_active": False}]
