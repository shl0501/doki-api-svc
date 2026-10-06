import psycopg

from app.services import app_settings
from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "120_store_in_app_purchase"
REVISION = "121_overseas_free"


def test_upgrade_adds_private_switch_turned_on(migration_db):
    _upgrade(REVISION)

    rows = _rows(
        migration_db,
        "SELECT value, is_public FROM app_config WHERE key = 'pricing.overseas_free'",
    )
    assert rows == [{"value": "true", "is_public": False}]
    assert app_settings.PRICING_OVERSEAS_FREE.parse(rows[0]["value"]) is True


def test_upgrade_keeps_operator_value(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO app_config (key, value, is_public, description) "
            "VALUES ('pricing.overseas_free', 'false', false, 'x')"
        )

    _upgrade(REVISION)

    assert _rows(
        migration_db, "SELECT value FROM app_config WHERE key = 'pricing.overseas_free'"
    ) == [{"value": "false"}]


def test_downgrade_removes_the_switch(migration_db):
    _upgrade(REVISION)
    _downgrade(BASE)

    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM app_config WHERE key = 'pricing.overseas_free'",
    ) == [{"n": 0}]
