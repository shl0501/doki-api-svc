"""유상 크레딧 유효기간 설정 행을 넣는다 — credit.paid_expire_months = 12.

KG이니시스가 크레딧 충전을 포인트 충전 업종으로 분류했고, 입점조건이 "충전한
포인트는 결제 시점부터 1년 이내 사용, 미사용분 소멸"이다. 충전 화면은 그렇게
고지하는데 원장은 유상 lot 을 무기한으로 만들고 있었다.

스키마는 바꾸지 않는다. `credit_lot.expires_at` 은 이미 있고, 지금까지 유상 lot 에는
비워 두었을 뿐이다. 이 리비전은 정책 값 한 행만 넣는다.

**이미 팔린 유상 크레딧에는 기한을 씌우지 않는다.** 이용약관 제8조 2항이 "표시하지
않은 유효기간을 사후에 적용하지 않습니다"라고 약속했다. 기존 lot 의 `expires_at` 은
NULL 로 남고, 이 리비전 이후에 결제된 것만 적립 시점에 만료일이 박힌다.

0 으로 바꾸면 이후 결제분은 다시 무기한이 된다. 이미 박힌 만료일은 그대로다.
"""

import sqlalchemy as sa
from alembic import op

revision = "103_paid_credit_expiry"
down_revision = "102_enable_preregister_offer"
branch_labels = None
depends_on = None

KEY = "credit.paid_expire_months"


def upgrade() -> None:
    op.get_bind().execute(
        sa.text(
            "INSERT INTO app_config (key, value, is_public, description) "
            "VALUES (:key, '12', :is_public, :description) "
            "ON CONFLICT (key) DO NOTHING"
        ),
        {
            "key": KEY,
            "is_public": False,
            "description": (
                "결제로 충전한 유상 크레딧의 유효기간(개월). 결제 시점부터 센다. 0 이면 무기한"
            ),
        },
    )


def downgrade() -> None:
    op.get_bind().execute(sa.text("DELETE FROM app_config WHERE key = :key"), {"key": KEY})
