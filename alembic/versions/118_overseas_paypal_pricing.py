"""해외 접속자 PayPal 결제의 국가→통화 표와 현지 가격을 `app_config` 에 넣는다.

왜: 국내(KR)는 KG이니시스 카드·KRW 그대로 두고, 그 밖의 나라는 포트원 V2 를 거친 PayPal 로
현지 통화 결제를 받는다. 가격과 국가→통화 매핑은 환율·시장 반응에 따라 배포 없이 바꿔야
하므로 코드가 아니라 이 표에 둔다(ADR-0026). 값의 모양과 지원 통화는
`app/services/app_settings.py` 가 검사한다.

가격은 사람이 읽는 금액 **문자열**로 적는다("0.99"). 서버가 통화의 최소 단위 정수(USD 센트)로
바꿔 포트원에 넘긴다. 숫자로 적으면 float 로 읽혀 0.9899… 가 될 수 있어 거절한다.

상품은 국내 상시 상품 id 5(110 크레딧, 1,000원)와 같은 것을 판다. PayPal 이 받지 않는 통화의
나라와 표에 없는 나라는 "*" 의 USD 로 낸다.

Revision ID: 118_overseas_paypal_pricing
Revises: 117_harin_stage2_stadium
Create Date: 2026-10-07
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "118_overseas_paypal_pricing"
down_revision = "117_harin_stage2_stadium"
branch_labels = None
depends_on = None


EUROZONE = [
    "AT", "BE", "CY", "DE", "EE", "ES", "FI", "FR", "GR", "HR", "IE", "IT",
    "LT", "LU", "LV", "MT", "NL", "PT", "SI", "SK",
    # 유로를 법정 통화로 쓰는 비회원국
    "AD", "MC", "SM", "VA", "ME", "XK",
]

COUNTRY_CURRENCY = {
    "*": "USD",
    "US": "USD",
    "JP": "JPY",
    "GB": "GBP",
    "AU": "AUD",
    "CA": "CAD",
    **{country: "EUR" for country in EUROZONE},
}

PRICES = {
    "5": {
        "USD": "0.99",
        "JPY": "120",
        "EUR": "0.99",
        "GBP": "0.89",
        "AUD": "1.49",
        "CAD": "1.29",
    }
}

ROWS = [
    (
        "payment.overseas.country_currency",
        json.dumps(COUNTRY_CURRENCY, sort_keys=True),
        '해외 접속 국가별 PayPal 결제 통화(JSON). "*" 는 표에 없는 나라. KR 은 적지 않는다(항상 카드·KRW)',
    ),
    (
        "payment.overseas.prices",
        json.dumps(PRICES),
        '해외(PayPal) 상품별 현지 가격(JSON). {"<package id>": {"USD": "0.99"}}. 가격이 없는 상품·통화는 해외에서 팔지 않는다',
    ),
]


def upgrade() -> None:
    table = sa.table(
        "app_config",
        sa.column("key", sa.String),
        sa.column("value", sa.Text),
        sa.column("is_public", sa.Boolean),
        sa.column("description", sa.Text),
    )
    conn = op.get_bind()
    existing = {row[0] for row in conn.execute(sa.text("SELECT key FROM app_config"))}
    rows = [
        {"key": key, "value": value, "is_public": False, "description": description}
        for key, value, description in ROWS
        if key not in existing  # 운영자가 먼저 넣어 둔 값은 덮지 않는다
    ]
    if rows:
        op.bulk_insert(table, rows)


def downgrade() -> None:
    conn = op.get_bind()
    for key, _value, _description in ROWS:
        conn.execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": key})
