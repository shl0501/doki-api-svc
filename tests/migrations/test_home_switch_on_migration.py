from tests.migrations.conftest import _downgrade, _rows, _upgrade


def _config(url):
    return {r["key"]: r["value"] for r in _rows(url, "SELECT key, value FROM app_config")}


def test_turns_on_home_and_ranking_only(migration_db):
    _upgrade("169_home_switch_on")
    config = _config(migration_db)
    assert config["android.home_enabled"] == "true"
    assert config["home.ranking_enabled"] == "true"
    assert config["home.daily_meet_enabled"] == "false"
    assert config["android.shorts_v2_enabled"] == "false"
    assert config["shorts.feed_unseen_first"] == "false"


def test_downgrade_turns_them_off(migration_db):
    _upgrade("169_home_switch_on")
    _downgrade("168_ui_copy")
    config = _config(migration_db)
    assert config["android.home_enabled"] == "false"
    assert config["home.ranking_enabled"] == "false"
