import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


def test_rename_keeps_handle_and_identifiers(migration_db):
    _upgrade("108_character_profile_card")
    with psycopg.connect(migration_db) as c:
        c.execute("INSERT INTO character(id,name,handle,character_uid) VALUES (8,'서지안','seo-jian',gen_random_uuid())")
    _upgrade("111_dev_show_yoon_chaerin")
    before = _rows(migration_db, "SELECT id, handle, character_uid FROM character WHERE handle='yoon-chaerin'")
    assert len(before) == 1
    _upgrade("112_rename_chaerin_to_gyuri")
    after = _rows(migration_db, "SELECT id, name, handle, character_uid FROM character WHERE handle='yoon-chaerin'")
    assert after[0]["name"] == "남규리"
    assert {k: after[0][k] for k in ("id", "handle", "character_uid")} == before[0]
    assert _rows(migration_db, "SELECT name FROM character WHERE id=8") == [{"name": "서지안"}]
    _downgrade("111_dev_show_yoon_chaerin")
    assert _rows(migration_db, "SELECT name FROM character WHERE handle='yoon-chaerin'") == [{"name": "윤채린"}]


def test_no_character_no_change(migration_db):
    _upgrade("112_rename_chaerin_to_gyuri")
    assert _rows(migration_db, "SELECT id FROM character") == []
