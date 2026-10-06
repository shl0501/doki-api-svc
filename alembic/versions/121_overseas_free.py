"""해외 접속자 무료 스위치 `pricing.overseas_free`(기본 true).

왜: 초반 마케팅을 위해 해외(KR 아님) 접속자는 크레딧이 드는 모든 것(유료 숏츠·갤러리,
특별행동, 사진 해금, 상품 구매)을 무료로 쓴다. 한국은 그대로 유료다. 관계 조건·성인 게이트는
그대로다 — 무료가 되는 것은 크레딧·가격뿐이다.

배포 없이 끄고 켜려고 `app_config` 한 줄로 둔다. 끄면 해외도 다시 유료가 되고, 무료로 연
콘텐츠는 다시 잠긴다(무료 기간에는 구매·소장 기록을 남기지 않는다):

    UPDATE app_config SET value = 'false' WHERE key = 'pricing.overseas_free';

운영자가 먼저 넣어 둔 행은 덮지 않는다.

Revision ID: 121_overseas_free
Revises: 120_store_in_app_purchase
Create Date: 2026-10-07
"""

import sqlalchemy as sa
from alembic import op


revision = "121_overseas_free"
down_revision = "120_store_in_app_purchase"
branch_labels = None
depends_on = None


KEY = "pricing.overseas_free"
DESCRIPTION = (
    "해외(KR 아님) 접속자는 크레딧이 드는 모든 것(유료 숏츠·갤러리·특별행동·사진·상품)을 "
    "무료로 쓴다. false 면 해외도 유료"
)


def upgrade() -> None:
    conn = op.get_bind()
    exists = conn.execute(
        sa.text("SELECT 1 FROM app_config WHERE key = :key"), {"key": KEY}
    ).first()
    if exists is not None:
        return
    table = sa.table(
        "app_config",
        sa.column("key", sa.String),
        sa.column("value", sa.Text),
        sa.column("is_public", sa.Boolean),
        sa.column("description", sa.Text),
    )
    op.bulk_insert(
        table,
        [{"key": KEY, "value": "true", "is_public": False, "description": DESCRIPTION}],
    )


def downgrade() -> None:
    op.get_bind().execute(
        sa.text("DELETE FROM app_config WHERE key = :key"), {"key": KEY}
    )
