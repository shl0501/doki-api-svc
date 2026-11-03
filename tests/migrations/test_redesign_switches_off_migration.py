from tests.migrations.conftest import _downgrade, _rows, _upgrade

SCREENS = (
    "android.home_enabled",
    "home.ranking_enabled",
    "android.shorts_v2_enabled",
    "android.shorts_play_first_enabled",
)


def _config(url):
    return {r["key"]: r["value"] for r in _rows(url, "SELECT key, value FROM app_config")}


def test_turns_off_new_screens_but_keeps_feed_order(migration_db):
    _upgrade("177_redesign_switches_off")
    config = _config(migration_db)
    assert {key: config[key] for key in SCREENS} == dict.fromkeys(SCREENS, "false")
    assert config["shorts.feed_unseen_first"] == "true"


def test_downgrade_turns_the_screens_back_on(migration_db):
    _upgrade("177_redesign_switches_off")
    _downgrade("176_locale_zh_hk")
    config = _config(migration_db)
    assert {key: config[key] for key in SCREENS} == dict.fromkeys(SCREENS, "true")
