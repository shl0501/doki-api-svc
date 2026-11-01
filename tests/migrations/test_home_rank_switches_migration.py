from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "164_hide_photo_shorts_posts"
REVISION = "165_home_rank_switches"
KEYS = ("home.ranking_enabled", "home.daily_meet_enabled", "home.daily_meet_ids")


def _config(url: str) -> dict[str, tuple[str, bool]]:
    return {
        row["key"]: (row["value"], row["is_public"])
        for row in _rows(url, "SELECT key, value, is_public FROM app_config")
    }


def test_adds_switches_off_and_private(migration_db):
    _upgrade(REVISION)
    config = _config(migration_db)
    assert config["home.ranking_enabled"] == ("false", False)
    assert config["home.daily_meet_enabled"] == ("false", False)
    assert config["home.daily_meet_ids"] == ("", False)


def test_downgrade_removes_switches(migration_db):
    _upgrade(REVISION)
    _downgrade(BASE)
    assert not any(key in _config(migration_db) for key in KEYS)
