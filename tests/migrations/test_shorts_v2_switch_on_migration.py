from tests.migrations.conftest import _downgrade, _rows, _upgrade


def _config(url):
    return {r["key"]: r["value"] for r in _rows(url, "SELECT key, value FROM app_config")}


def test_turns_on_shorts_v2_but_not_feed_order(migration_db):
    _upgrade("170_shorts_v2_switch_on")
    config = _config(migration_db)
    assert config["android.shorts_v2_enabled"] == "true"
    assert config["shorts.feed_unseen_first"] == "false"


def test_downgrade_turns_it_off(migration_db):
    _upgrade("170_shorts_v2_switch_on")
    _downgrade("169_home_switch_on")
    assert _config(migration_db)["android.shorts_v2_enabled"] == "false"
