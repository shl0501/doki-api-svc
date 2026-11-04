"""빌링키(저장한 카드) 등록·결제를 여는 접속 국가를 정책 값으로 넣는다. 기본은 KR 하나다.

왜: 2026-10-28 결정 — 빌링은 일단 국내만 열고, 여는 나라는 배포 없이 바꿀 수 있게 정책 값으로
둔다(ADR-0026). 해외 사용자는 PayPal 단건 결제로 산다. 지금까지는 빌링 라우트가 접속 국가를
보지 않아 해외에서도 빌링키를 등록·결제할 수 있었다(2026-10-28 구조 점검 F02).

운영자가 먼저 넣어 둔 값은 덮지 않는다. downgrade 는 행을 지운다.

Revision ID: 181_billing_allowed_countries
Revises: 180_subscription_ui_copy
Create Date: 2026-11-04
"""

import sqlalchemy as sa
from alembic import op


revision = "181_billing_allowed_countries"
down_revision = "180_subscription_ui_copy"
branch_labels = None
depends_on = None

KEY = "payment.billing.allowed_countries"
VALUE = "KR"
DESCRIPTION = (
    "빌링키(저장한 카드) 등록·결제를 여는 접속 국가(ISO 3166-1 alpha-2, 쉼표 구분). "
    "빈 값이면 아무 데서도 열지 않는다"
)


def upgrade() -> None:
    bind = op.get_bind()
    exists = bind.execute(
        sa.text("SELECT 1 FROM app_config WHERE key = :key"), {"key": KEY}
    ).scalar()
    if exists is None:
        table = sa.table(
            "app_config",
            sa.column("key", sa.String),
            sa.column("value", sa.Text),
            sa.column("is_public", sa.Boolean),
            sa.column("description", sa.Text),
        )
        op.bulk_insert(
            table,
            [{"key": KEY, "value": VALUE, "is_public": False, "description": DESCRIPTION}],
        )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM app_config WHERE key = :key").bindparams(key=KEY))
