import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "121_overseas_free"
REVISION = "122_open_store_iap"


def test_upgrade_opens_switches_and_prices(migration_db):
    _upgrade(REVISION)

    assert _rows(
        migration_db,
        "SELECT key, value, is_public FROM app_config "
        "WHERE key IN ('payment.iap_enabled', 'android.store.sells_digital_goods') ORDER BY key",
    ) == [
        {"key": "android.store.sells_digital_goods", "value": "true", "is_public": True},
        {"key": "payment.iap_enabled", "value": "true", "is_public": True},
    ]
    assert _rows(
        migration_db, "SELECT id, price FROM credit_package WHERE id BETWEEN 201 AND 204 ORDER BY id"
    ) == [
        {"id": 201, "price": 5000},
        {"id": 202, "price": 10000},
        {"id": 203, "price": 20000},
        {"id": 204, "price": 50000},
    ]


def test_upgrade_keeps_operator_price(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute("UPDATE credit_package SET price = 4900 WHERE id = 201")

    _upgrade(REVISION)

    assert _rows(migration_db, "SELECT price FROM credit_package WHERE id = 201") == [{"price": 4900}]


def test_downgrade_closes_sales(migration_db):
    _upgrade(REVISION)
    _downgrade(BASE)

    assert _rows(
        migration_db,
        "SELECT value FROM app_config "
        "WHERE key IN ('payment.iap_enabled', 'android.store.sells_digital_goods')",
    ) == [{"value": "false"}, {"value": "false"}]
    assert _rows(
        migration_db, "SELECT count(*) AS n FROM credit_package WHERE id BETWEEN 201 AND 204 AND price > 0"
    ) == [{"n": 0}]
