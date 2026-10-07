import json

import psycopg

from app.services import app_settings
from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "122_open_store_iap"
REVISION = "123_overseas_package_prices"


def _prices(db):
    return json.loads(
        _rows(db, "SELECT value FROM app_config WHERE key = 'payment.overseas.prices'")[0]["value"]
    )


def test_upgrade_prices_new_packages_and_keeps_free_switch(migration_db):
    _upgrade(REVISION)

    prices = _prices(migration_db)
    assert prices["201"] == {"USD": "4.99", "JPY": "600", "EUR": "4.99"}
    assert prices["204"]["USD"] == "49.99"
    assert prices["5"]["USD"] == "0.99"
    app_settings.PAYMENT_OVERSEAS_PRICES.parse(json.dumps(prices))
    assert _rows(
        migration_db, "SELECT value FROM app_config WHERE key = 'pricing.overseas_free'"
    ) == [{"value": "true"}]


def test_upgrade_keeps_operator_price(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "UPDATE app_config SET value = %s WHERE key = 'payment.overseas.prices'",
            (json.dumps({"5": {"USD": "0.99"}, "201": {"USD": "3.99"}}),),
        )
    _upgrade(REVISION)
    assert _prices(migration_db)["201"] == {"USD": "3.99"}


def test_downgrade_removes_prices(migration_db):
    _upgrade(REVISION)
    _downgrade(BASE)
    assert "201" not in _prices(migration_db)
    assert _rows(
        migration_db, "SELECT value FROM app_config WHERE key = 'pricing.overseas_free'"
    ) == [{"value": "true"}]
