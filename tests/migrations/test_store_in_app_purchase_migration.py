import json

import psycopg

from app.services import app_settings
from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "119_overseas_adult_self_declare"
REVISION = "120_store_in_app_purchase"


def test_upgrade_adds_store_columns_closed_switch_mapping_and_hidden_packages(migration_db):
    _upgrade(REVISION)

    columns = {
        r["column_name"]
        for r in _rows(
            migration_db,
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'payment'",
        )
    }
    assert {"store_product_id", "store_environment", "store_order_id"} <= columns

    config = {
        r["key"]: (r["value"], r["is_public"])
        for r in _rows(
            migration_db,
            "SELECT key, value, is_public FROM app_config "
            "WHERE key IN ('payment.iap_enabled', 'iap.products')",
        )
    }
    assert config["payment.iap_enabled"] == ("false", True)
    mapping = app_settings.IAP_PRODUCTS.parse(config["iap.products"][0])
    assert mapping["ios"] == {
        5: "com.dokilabs.credits.110",
        201: "com.dokilabs.credits.550",
        202: "com.dokilabs.credits.1200",
        203: "com.dokilabs.credits.2500",
        204: "com.dokilabs.credits.6500",
    }
    assert mapping["android"][204] == "credits_6500"

    packages = _rows(
        migration_db,
        "SELECT id, paid_credit + bonus_credit AS credits, price, offer_code FROM credit_package "
        "WHERE id BETWEEN 201 AND 204 ORDER BY id",
    )
    # 판매 꺼짐(가격 0)이라 웹 목록에도 앱 목록에도 나오지 않는다.
    assert [(r["id"], r["credits"], r["price"], r["offer_code"]) for r in packages] == [
        (201, 550, 0, None),
        (202, 1200, 0, None),
        (203, 2500, 0, None),
        (204, 6500, 0, None),
    ]


def test_upgrade_keeps_operator_values_and_foreign_packages(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO credit_package (id, paid_credit, bonus_credit, price) VALUES (201, 9, 0, 777)"
        )
        connection.execute(
            "INSERT INTO app_config (key, value, is_public, description) "
            "VALUES ('payment.iap_enabled', 'true', true, 'x')"
        )

    _upgrade(REVISION)

    assert _rows(migration_db, "SELECT paid_credit, price FROM credit_package WHERE id = 201") == [
        {"paid_credit": 9, "price": 777}
    ]
    assert _rows(
        migration_db, "SELECT value FROM app_config WHERE key = 'payment.iap_enabled'"
    ) == [{"value": "true"}]


def test_downgrade_removes_what_upgrade_added(migration_db):
    _upgrade(REVISION)
    _downgrade(BASE)

    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM app_config WHERE key IN ('payment.iap_enabled', 'iap.products')",
    ) == [{"n": 0}]
    assert _rows(
        migration_db, "SELECT count(*) AS n FROM credit_package WHERE id BETWEEN 201 AND 204"
    ) == [{"n": 0}]
    assert json.dumps(
        _rows(
            migration_db,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'payment' AND column_name LIKE 'store_%'",
        )
    ) == "[]"
