"""해외 PayPal 가격 행(118). PostgreSQL 이 필요하다(`MIGRATION_TEST_DATABASE_URL`)."""

import json

import psycopg

from app.services import app_settings
from tests.migrations.conftest import _downgrade, _rows, _upgrade

BASE = "117_harin_stage2_stadium"
REVISION = "118_overseas_paypal_pricing"
KEYS = ("payment.overseas.country_currency", "payment.overseas.prices")


def _values(url: str) -> dict[str, tuple[str, bool]]:
    rows = _rows(
        url,
        "SELECT key, value, is_public FROM app_config WHERE key IN "
        "('payment.overseas.country_currency', 'payment.overseas.prices')",
    )
    return {r["key"]: (r["value"], r["is_public"]) for r in rows}


def test_upgrade_inserts_private_rows_the_parser_accepts(migration_db):
    _upgrade(REVISION)
    values = _values(migration_db)
    assert set(values) == set(KEYS)
    assert all(is_public is False for _value, is_public in values.values())

    countries = app_settings.PAYMENT_OVERSEAS_COUNTRY_CURRENCY.parse(
        values["payment.overseas.country_currency"][0]
    )
    assert countries["*"] == "USD" and countries["JP"] == "JPY" and countries["FR"] == "EUR"
    prices = app_settings.PAYMENT_OVERSEAS_PRICES.parse(values["payment.overseas.prices"][0])
    assert prices == {
        "5": {"USD": 99, "JPY": 120, "EUR": 99, "GBP": 89, "AUD": 149, "CAD": 129}
    }


def test_upgrade_keeps_operator_values_and_downgrade_removes_rows(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO app_config (key, value, is_public) VALUES (%s, %s, false)",
            ("payment.overseas.prices", json.dumps({"5": {"USD": "1.09"}})),
        )
    _upgrade(REVISION)
    assert json.loads(_values(migration_db)["payment.overseas.prices"][0]) == {
        "5": {"USD": "1.09"}
    }

    _downgrade(BASE)
    assert _values(migration_db) == {}
