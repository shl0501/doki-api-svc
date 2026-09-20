"""캐릭터 콘텐츠 이용 등급을 ALL/ADULT 두 단계로 둔다.

기존 콘텐츠는 지금까지 누구에게나 노출됐으므로 ALL 로 백필한다. 실제 성인 캐릭터는
운영자가 ADULT 로 지정하는 순간 프로필·하위 미디어·대화·구매가 같은 정책을 따른다.

Revision ID: 084_character_audience_rating
Revises: 083_repair_affinity_ledger
Create Date: 2026-09-21
"""

from alembic import op
import sqlalchemy as sa


revision = "084_character_audience_rating"
down_revision = "083_repair_affinity_ledger"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "character",
        sa.Column(
            "audience_rating",
            sa.String(length=10),
            server_default=sa.text("'ALL'"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_character_audience_rating",
        "character",
        "audience_rating IN ('ALL','ADULT')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_character_audience_rating", "character", type_="check"
    )
    op.drop_column("character", "audience_rating")
