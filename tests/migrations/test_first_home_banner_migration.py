from tests.migrations.conftest import _downgrade, _rows, _upgrade


def test_adds_one_live_banner_with_all_languages(migration_db):
    _upgrade("171_first_home_banner")
    rows = _rows(migration_db, "SELECT texts, link_type, link_value, is_active FROM home_banner")
    assert len(rows) == 1
    assert (rows[0]["link_type"], rows[0]["link_value"], rows[0]["is_active"]) == ("character", "10", True)
    assert set(rows[0]["texts"]) == {"ko", "en", "ja", "hi", "es"}
    assert rows[0]["texts"]["ko"]["title"] == "강하린이 왔어요"


def test_downgrade_removes_only_that_banner(migration_db):
    _upgrade("171_first_home_banner")
    _downgrade("170_shorts_v2_switch_on")
    assert _rows(migration_db, "SELECT id FROM home_banner") == []
