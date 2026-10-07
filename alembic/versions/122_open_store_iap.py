"""스토어 인앱결제(안드로이드)를 연다: 판매 스위치 둘을 켜고 새 패키지 넷에 가격을 넣는다.

왜: 120 은 상품·스위치를 꺼진 채로 넣었다. Play Console 에 상품 다섯(credits_110~6500)이
활성화됐고 서버에 Play 검증 키(GOOGLE_PLAY_*)가 들어갔으므로 판매를 연다. 손으로 운영 DB 를
고치지 않고 마이그레이션으로 남겨 무엇이 언제 켜졌는지 기록하고 되돌릴 수 있게 한다.

- `payment.iap_enabled` → true. iOS 도 같은 키를 보지만 StoreKit 이 들어간 iOS 빌드(#85 이후)는
  아직 배포된 적이 없어 지금은 안드로이드에만 열린다. 애플 상품을 만들기 전에 iOS 빌드를 내면
  이 값을 먼저 확인한다.
- `android.store.sells_digital_goods` → true(공개). 행이 없어 앱 기본값(false)이었다.
- 패키지 201~204 에 가격(120 docstring 의 값). 가격 0 인 행만 고친다 — 운영자가 이미 다른
  값을 넣었으면 덮지 않는다. 웹(KR)에도 같은 패키지가 보이게 된다.

끄기(배포 없이):

    UPDATE app_config SET value = 'false' WHERE key = 'payment.iap_enabled';

Revision ID: 122_open_store_iap
Revises: 121_overseas_free
Create Date: 2026-10-07
"""

import sqlalchemy as sa
from alembic import op


revision = "122_open_store_iap"
down_revision = "121_overseas_free"
branch_labels = None
depends_on = None


PRICES = [(201, 5000), (202, 10000), (203, 20000), (204, 50000)]
SELLS_KEY = "android.store.sells_digital_goods"
SELLS_DESCRIPTION = "안드로이드 앱이 디지털 재화(유료 콘텐츠·크레딧 잔액)를 보이고 파는가"


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("UPDATE app_config SET value = 'true' WHERE key = 'payment.iap_enabled'"))
    bind.execute(
        sa.text(
            "INSERT INTO app_config (key, value, is_public, description) "
            "VALUES (:key, 'true', true, :description) "
            "ON CONFLICT (key) DO UPDATE SET value = 'true'"
        ),
        {"key": SELLS_KEY, "description": SELLS_DESCRIPTION},
    )
    for package_id, price in PRICES:
        bind.execute(
            sa.text("UPDATE credit_package SET price = :price WHERE id = :id AND COALESCE(price, 0) = 0"),
            {"id": package_id, "price": price},
        )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(sa.text("UPDATE app_config SET value = 'false' WHERE key = 'payment.iap_enabled'"))
    bind.execute(
        sa.text("UPDATE app_config SET value = 'false' WHERE key = :key"), {"key": SELLS_KEY}
    )
    for package_id, price in PRICES:
        bind.execute(
            sa.text("UPDATE credit_package SET price = 0 WHERE id = :id AND price = :price"),
            {"id": package_id, "price": price},
        )
