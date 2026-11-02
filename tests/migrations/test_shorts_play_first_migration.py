from tests.migrations.conftest import _downgrade, _rows, _upgrade


def _config(url):
    return {r["key"]: (r["value"], r["is_public"]) for r in _rows(url, "SELECT key, value, is_public FROM app_config")}


def test_adds_switch_off(migration_db):
    _upgrade("174_shorts_play_first_switch")
    config = _config(migration_db)
    assert config["android.shorts_play_first_enabled"] == ("false", True)
    assert config["android.shorts_play_first_member_ids"] == ("", False)


def test_downgrade_removes_switch(migration_db):
    _upgrade("174_shorts_play_first_switch")
    _downgrade("173_second_home_banner")
    assert "android.shorts_play_first_enabled" not in _config(migration_db)


def test_turns_it_on_then_off(migration_db):
    _upgrade("175_shorts_play_first_on")
    assert _config(migration_db)["android.shorts_play_first_enabled"] == ("true", True)
    _downgrade("174_shorts_play_first_switch")
    assert _config(migration_db)["android.shorts_play_first_enabled"] == ("false", True)
