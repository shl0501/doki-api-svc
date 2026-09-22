"""계정 콘텐츠 언어를 추가한다.

Revision ID: 089_member_content_locale
Revises: 088_stage_intro_panels
"""
from alembic import op
import sqlalchemy as sa

revision = "089_member_content_locale"
down_revision = "088_stage_intro_panels"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "member",
        sa.Column("content_locale", sa.String(16), nullable=False, server_default="ko"),
    )
    op.create_check_constraint(
        "ck_member_content_locale", "member", "content_locale IN ('ko', 'en', 'ja')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_member_content_locale", "member", type_="check")
    op.drop_column("member", "content_locale")
