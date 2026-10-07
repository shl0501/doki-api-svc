"""해외(PayPal) 가격표에 새 패키지 넷의 가격을 넣는다.

왜: PayPal 직접 연동(PAYPAL_CLIENT_ID/SECRET)으로 해외 결제를 받을 수 있게 됐다. 해외에서
110 크레딧 하나만 팔던 것을 국내와 같은 다섯 상품으로 맞춘다.

- `payment.overseas.prices` 에 201~204 의 USD·JPY·EUR 가격을 더한다(120 docstring 의 달러값,
  엔은 기존 110 상품과 같은 비율). 이미 운영자가 넣은 패키지 가격은 덮지 않는다.

`pricing.overseas_free` 는 건드리지 않는다 — 웹은 기능별 무료 규칙(웹 무료 설계)으로 따로 가고,
이 스위치는 앱의 해외 무료로만 남는다.

Revision ID: 123_overseas_package_prices
Revises: 122_open_store_iap
Create Date: 2026-10-07
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "123_overseas_package_prices"
down_revision = "122_open_store_iap"
branch_labels = None
depends_on = None


PRICES_KEY = "payment.overseas.prices"
NEW_PRICES = {
    "201": {"USD": "4.99", "JPY": "600", "EUR": "4.99"},
    "202": {"USD": "9.99", "JPY": "1200", "EUR": "9.99"},
    "203": {"USD": "19.99", "JPY": "2400", "EUR": "19.99"},
    "204": {"USD": "49.99", "JPY": "6000", "EUR": "49.99"},
}


def _read_prices(bind) -> dict | None:
    row = bind.execute(
        sa.text("SELECT value FROM app_config WHERE key = :key"), {"key": PRICES_KEY}
    ).first()
    if row is None:
        return None
    try:
        value = json.loads(row[0] or "{}")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def upgrade() -> None:
    bind = op.get_bind()
    prices = _read_prices(bind)
    if prices is not None:
        for package_id, table in NEW_PRICES.items():
            prices.setdefault(package_id, table)
        bind.execute(
            sa.text("UPDATE app_config SET value = :value WHERE key = :key"),
            {"key": PRICES_KEY, "value": json.dumps(prices, sort_keys=True)},
        )


def downgrade() -> None:
    bind = op.get_bind()
    prices = _read_prices(bind)
    if prices is not None:
        for package_id, table in NEW_PRICES.items():
            if prices.get(package_id) == table:
                prices.pop(package_id)
        bind.execute(
            sa.text("UPDATE app_config SET value = :value WHERE key = :key"),
            {"key": PRICES_KEY, "value": json.dumps(prices, sort_keys=True)},
        )
