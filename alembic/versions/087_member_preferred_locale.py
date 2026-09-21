"""회원 UI 언어 선택값을 저장한다.

Revision ID: 087_member_preferred_locale
Revises: 086_dev_media_review_fix
Create Date: 2026-09-22
"""

from alembic import op
import sqlalchemy as sa


revision = "087_member_preferred_locale"
down_revision = "086_dev_media_review_fix"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("member", sa.Column("preferred_locale", sa.String(length=10), nullable=True))
    op.create_check_constraint(
        "ck_member_preferred_locale",
        "member",
        "preferred_locale IS NULL OR preferred_locale IN ('ko-KR', 'en-US')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_member_preferred_locale", "member", type_="check")
    op.drop_column("member", "preferred_locale")
