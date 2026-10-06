"""앱 인앱결제(애플·구글) 소모성 크레딧: 결제 기록 칸, 상품 매핑, 판매 스위치, 새 패키지 넷.

왜: 앱 스토어 정책상 앱 안의 디지털 재화는 스토어 결제로만 팔 수 있다. 웹(포트원)과 같은
크레딧을 스토어로도 판다(ADR-0031).

- `payment` 를 넓힌다. 새 표를 만들지 않는 이유: 회수·결제 내역·정산이 이미 `payment` 를 본다.
  스토어 거래 id 는 `provider_payment_id` 에, 멱등은 기존 `(provider, provider_payment_id)` 유일
  제약에 맡긴다. 스토어만의 값 셋(`store_product_id`·`store_environment`·`store_order_id`)만 더한다.
- `iap.products`: 패키지 id → 스토어 상품 ID. 첫 심사에 다섯 상품을 모두 올려 두므로 다섯 줄을
  다 넣는다. 앱에 보이는 것은 **판매 중인 패키지(가격 > 0) 중 매핑이 있는 것**뿐이다.
- `payment.iap_enabled`: 꺼진 채로 넣는다. 스토어 계약·상품 승인 뒤 운영자가 켠다.
- 새 패키지 넷(201~204)은 **가격 0(판매 꺼짐)** 으로 넣는다. 이 표에는 활성 칸이 없고
  "가격 0 = 내림" 이 기존 규약이다(credit-commerce 도메인). 켤 때는 가격을 적는다:

      UPDATE credit_package SET price = 5000  WHERE id = 201;  -- 550
      UPDATE credit_package SET price = 10000 WHERE id = 202;  -- 1200
      UPDATE credit_package SET price = 20000 WHERE id = 203;  -- 2500
      UPDATE credit_package SET price = 50000 WHERE id = 204;  -- 6500

  유·무상 비율은 기존 110 상품(100 + 10, 1,000원)처럼 **1,000원당 유상 100** 으로 잡았다.
  나머지는 보너스(무상)다. 운영자가 확인하고 고친다.

id 를 201~204 로 고정한 이유는 100 과 같다 — 시드가 id 를 직접 넣어 시퀀스를 믿을 수 없고,
매핑이 id 를 가리키므로 값이 정해져 있어야 한다. 이미 그 id 를 누가 쓰고 있으면 건드리지 않는다.

Revision ID: 120_store_in_app_purchase
Revises: 119_overseas_adult_self_declare
Create Date: 2026-10-07
"""

import json

import sqlalchemy as sa
from alembic import op


revision = "120_store_in_app_purchase"
down_revision = "119_overseas_adult_self_declare"
branch_labels = None
depends_on = None


# (id, 유상, 무상, 판매가 KRW — 넣지 않고 주석으로만 남긴다)
STORE_PACKAGES = [
    (201, 500, 50),  # 550 크레딧, 5,000원 / $4.99
    (202, 1000, 200),  # 1,200 크레딧, 10,000원 / $9.99
    (203, 2000, 500),  # 2,500 크레딧, 20,000원 / $19.99
    (204, 5000, 1500),  # 6,500 크레딧, 50,000원 / $49.99
]

IAP_PRODUCTS = {
    "ios": {
        "5": "com.dokilabs.credits.110",
        "201": "com.dokilabs.credits.550",
        "202": "com.dokilabs.credits.1200",
        "203": "com.dokilabs.credits.2500",
        "204": "com.dokilabs.credits.6500",
    },
    "android": {
        "5": "credits_110",
        "201": "credits_550",
        "202": "credits_1200",
        "203": "credits_2500",
        "204": "credits_6500",
    },
}

SETTINGS = [
    (
        "payment.iap_enabled",
        "false",
        "앱 인앱결제(애플·구글) 크레딧 구매를 연다. false 면 검증·지급 라우트가 503 이다(환불 회수는 계속 받는다)",
    ),
    (
        "iap.products",
        json.dumps(IAP_PRODUCTS),
        '크레딧 패키지 id → 스토어 상품 ID(JSON). {"ios":{"5":"com.dokilabs.credits.110"},"android":{"5":"credits_110"}}',
    ),
]


def upgrade() -> None:
    op.add_column("payment", sa.Column("store_product_id", sa.String(length=255), nullable=True))
    op.add_column("payment", sa.Column("store_environment", sa.String(length=20), nullable=True))
    op.add_column("payment", sa.Column("store_order_id", sa.String(length=255), nullable=True))

    bind = op.get_bind()
    for package_id, paid, bonus in STORE_PACKAGES:
        bind.execute(
            sa.text(
                "INSERT INTO credit_package (id, paid_credit, bonus_credit, price) "
                "VALUES (:id, :paid, :bonus, 0) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            {"id": package_id, "paid": paid, "bonus": bonus},
        )
    for key, value, description in SETTINGS:
        bind.execute(
            sa.text(
                "INSERT INTO app_config (key, value, is_public, description) "
                "VALUES (:key, :value, true, :description) "
                "ON CONFLICT (key) DO NOTHING"  # 운영자가 먼저 넣어 둔 값은 덮지 않는다
            ),
            {"key": key, "value": value, "description": description},
        )


def downgrade() -> None:
    bind = op.get_bind()
    for key, _value, _description in SETTINGS:
        bind.execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": key})
    # 결제가 걸린 상품은 지우지 않는다. 주문 기록이 가리키는 행이다. 판매가 아직 꺼진(가격 0)
    # 행만 지운다 — 운영자가 가격을 넣어 판 상품은 남긴다.
    for package_id, paid, bonus in STORE_PACKAGES:
        bind.execute(
            sa.text(
                "DELETE FROM credit_package WHERE id = :id "
                "AND paid_credit = :paid AND bonus_credit = :bonus AND COALESCE(price, 0) = 0 "
                "AND NOT EXISTS (SELECT 1 FROM payment WHERE payment.credit_package_id = credit_package.id)"
            ),
            {"id": package_id, "paid": paid, "bonus": bonus},
        )
    op.drop_column("payment", "store_order_id")
    op.drop_column("payment", "store_environment")
    op.drop_column("payment", "store_product_id")
