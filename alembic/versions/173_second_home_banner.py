"""홈 배너 둘째 장 — 윤서린 소개(2026-11-03 사용자 지시).

배너가 저절로 넘어가는지 보려고 한 장 더 넣는다. downgrade 는 이 행만 지운다.

Revision ID: 173_second_home_banner
Revises: 172_shorts_unseen_first_on
Create Date: 2026-11-03
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision = "173_second_home_banner"
down_revision = "172_shorts_unseen_first_on"
branch_labels = None
depends_on = None

IMAGE = "https://cdn.dev.dokilabs.com/api-svc/public/characters/12/b86320a9a1e044d899edd1203e89df62/thumb.jpg"
TEXTS = {
    "ko": {"badge": "새 캐릭터", "title": "윤서린이 왔어요", "subtitle": "27세 · 정형외과 외래 간호사"},
    "en": {"badge": "New", "title": "Yoon Seorin is here", "subtitle": "27 · Orthopedic outpatient nurse"},
    "ja": {"badge": "新キャラ", "title": "ユン・ソリンが来たよ", "subtitle": "27歳 · 整形外科外来の看護師"},
    "hi": {"badge": "नया किरदार", "title": "यून सोरिन आ गई है", "subtitle": "27 · ऑर्थोपेडिक्स ओपीडी नर्स"},
    "es": {"badge": "Nuevo", "title": "Ha llegado Yoon Seorin", "subtitle": "27 · Enfermera de ortopedia"},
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
        [{"texts": TEXTS, "image_url": IMAGE, "link_type": "character", "link_value": "12", "sort_order": 20, "is_active": True}],
    )


def downgrade() -> None:
    op.execute(
        sa.text("DELETE FROM home_banner WHERE image_url = :image AND link_value = '12'").bindparams(image=IMAGE)
    )
