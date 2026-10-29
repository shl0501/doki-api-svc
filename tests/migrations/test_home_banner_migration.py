from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "157_character_category"
REVISION = "158_home_banner"


def _config(url: str) -> dict[str, tuple[str, bool]]:
    return {
        row["key"]: (row["value"], row["is_public"])
        for row in _rows(url, "SELECT key, value, is_public FROM app_config")
    }


def test_creates_banner_table_and_home_switches_off(migration_db):
    _upgrade(REVISION)

    config = _config(migration_db)
    assert config["android.home_enabled"] == ("false", True)
    assert config["home.new_character_ids"] == ("", False)
    assert _rows(migration_db, "SELECT count(*) AS n FROM home_banner")[0]["n"] == 0


def test_downgrade_drops_banner_table_and_settings(migration_db):
    _upgrade(REVISION)

    _downgrade(BASE)

    config = _config(migration_db)
    assert "android.home_enabled" not in config
    assert "home.new_character_ids" not in config
    tables = {
        row["table_name"]
        for row in _rows(
            migration_db,
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'",
        )
    }
    assert "home_banner" not in tables
