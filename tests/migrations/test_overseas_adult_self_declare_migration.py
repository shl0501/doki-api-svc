import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade

BASE = "118_overseas_paypal_pricing"
HEAD = "119_overseas_adult_self_declare"


def test_self_declare_columns_and_settings_round_trip(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute("INSERT INTO member (nickname) VALUES ('m')")
        # 운영자가 먼저 넣어 둔 값은 덮지 않는다.
        connection.execute(
            "INSERT INTO app_config (key, value, is_public, description) "
            "VALUES ('adult.blocked_countries', 'DE', false, 'x')"
        )

    _upgrade(HEAD)
    settings = {
        row["key"]: (row["value"], row["is_public"])
        for row in _rows(
            migration_db,
            "SELECT key, value, is_public FROM app_config WHERE key LIKE 'adult.%'",
        )
    }
    assert settings["adult.overseas_self_declare_enabled"] == ("true", False)
    assert settings["adult.blocked_countries"] == ("DE", False)
    regions = settings["adult.blocked_us_regions"][0].split(",")
    assert {"TX", "UT", "VA", "FL"} <= set(regions)
    assert _rows(
        migration_db,
        "SELECT adult_self_declared_at, adult_self_declared_country, adult_self_declared_region FROM member",
    ) == [
        {
            "adult_self_declared_at": None,
            "adult_self_declared_country": None,
            "adult_self_declared_region": None,
        }
    ]

    _downgrade(BASE)
    assert _rows(migration_db, "SELECT key FROM app_config WHERE key LIKE 'adult.%'") == []
    _upgrade(HEAD)
