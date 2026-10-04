import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


def test_hides_only_yui_and_daeun_and_rolls_back(migration_db):
    _upgrade("112_rename_chaerin_to_gyuri")
    with psycopg.connect(migration_db) as c:
        for cid, handle in ((3, "yui"), (7, "daeun"), (8, "seo-jian")):
            c.execute(f"INSERT INTO character(id,name,handle,character_uid,is_active) VALUES ({cid},'{handle}','{handle}',gen_random_uuid(),true)")
    _upgrade("113_hide_yui_and_daeun")
    assert _rows(migration_db, "SELECT handle, is_active FROM character ORDER BY id") == [
        {"handle": "yui", "is_active": False},
        {"handle": "daeun", "is_active": False},
        {"handle": "seo-jian", "is_active": True},
    ]
    _downgrade("112_rename_chaerin_to_gyuri")
    assert {r["is_active"] for r in _rows(migration_db, "SELECT is_active FROM character")} == {True}
