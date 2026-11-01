from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "162_payment_provider_call_only"
REVISION = "163_shorts_view"
KEYS = (
    "android.home_member_ids",
    "android.shorts_v2_enabled",
    "android.shorts_v2_member_ids",
    "shorts.feed_unseen_first",
)


def _config(url: str) -> dict[str, tuple[str, bool]]:
    return {
        row["key"]: (row["value"], row["is_public"])
        for row in _rows(url, "SELECT key, value, is_public FROM app_config")
    }


def _tables(url: str) -> set[str]:
    return {
        row["table_name"]
        for row in _rows(
            url, "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        )
    }


def test_creates_view_table_with_every_switch_off(migration_db):
    _upgrade(REVISION)

    config = _config(migration_db)
    assert config["android.shorts_v2_enabled"] == ("false", True)
    assert config["shorts.feed_unseen_first"] == ("false", False)
    assert config["android.shorts_v2_member_ids"] == ("", False)
    assert config["android.home_member_ids"] == ("", False)
    assert "shorts_view" in _tables(migration_db)


def test_downgrade_drops_view_table_and_settings(migration_db):
    _upgrade(REVISION)

    _downgrade(BASE)

    config = _config(migration_db)
    assert not any(key in config for key in KEYS)
    assert "shorts_view" not in _tables(migration_db)
