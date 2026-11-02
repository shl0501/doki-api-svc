"""홈 배너 첫 장 — 강하린 소개(2026-11-03 사용자 지시).

배너 행이 없으면 새 홈 맨 위가 빈다. 앱에 박지 않고 행으로 넣는다. downgrade 는 이 행만 지운다.

Revision ID: 171_first_home_banner
Revises: 170_shorts_v2_switch_on
Create Date: 2026-11-03
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "171_first_home_banner"
down_revision = "170_shorts_v2_switch_on"
branch_labels = None
depends_on = None

IMAGE = "https://cdn.dev.dokilabs.com/api-svc/public/characters/10/3e533604041d4976ae7b9fcc3825fc46/thumb.jpg"
TEXTS = {
    "ko": {"badge": "새 캐릭터", "title": "강하린이 왔어요", "subtitle": "23세 · 치어리더"},
    "en": {"badge": "New", "title": "Kang Harin is here", "subtitle": "23 · Cheerleader"},
    "ja": {"badge": "新キャラ", "title": "カン・ハリンが来たよ", "subtitle": "23歳 · チアリーダー"},
    "hi": {"badge": "नया किरदार", "title": "कांग हारिन आ गई है", "subtitle": "23 · चीयरलीडर"},
    "es": {"badge": "Nuevo", "title": "Ha llegado Kang Harin", "subtitle": "23 · Porrista"},
}


def upgrade() -> None:
    table = sa.table(
        "home_banner",
        sa.column("texts", sa.JSON().with_variant(postgresql.JSONB(), "postgresql")),
        sa.column("image_url", sa.Text),
        sa.column("link_type", sa.String),
        sa.column("link_value", sa.Text),
        sa.column("sort_order", sa.Integer),
        sa.column("is_active", sa.Boolean),
    )
    op.bulk_insert(
        table,
        [{"texts": TEXTS, "image_url": IMAGE, "link_type": "character", "link_value": "10", "sort_order": 10, "is_active": True}],
    )


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM home_banner WHERE image_url = :image AND link_value = '10'").bindparams(image=IMAGE)
    )
