from tests.migrations.conftest import _downgrade, _rows, _upgrade


def test_adds_second_banner_after_the_first(migration_db):
    _upgrade("173_second_home_banner")
    rows = _rows(migration_db, "SELECT link_value FROM home_banner ORDER BY sort_order")
    assert [r["link_value"] for r in rows] == ["10", "12"]


def test_downgrade_keeps_the_first_banner(migration_db):
    _upgrade("173_second_home_banner")
    _downgrade("172_shorts_unseen_first_on")
    assert [r["link_value"] for r in _rows(migration_db, "SELECT link_value FROM home_banner")] == ["10"]
