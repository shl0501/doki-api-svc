from tests.migrations.conftest import _downgrade, _rows, _upgrade


def _config(url):
    return {r["key"]: r["value"] for r in _rows(url, "SELECT key, value FROM app_config")}


def test_turns_on_unseen_first(migration_db):
    _upgrade("172_shorts_unseen_first_on")
    assert _config(migration_db)["shorts.feed_unseen_first"] == "true"


def test_downgrade_turns_it_off(migration_db):
    _upgrade("172_shorts_unseen_first_on")
    _downgrade("171_first_home_banner")
    assert _config(migration_db)["shorts.feed_unseen_first"] == "false"
