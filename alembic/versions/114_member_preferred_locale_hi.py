"""UI 선호 언어에 힌디어를 추가한다.

Revision ID: 114_member_preferred_locale_hi
Revises: 113_hide_yui_and_daeun
Create Date: 2026-10-05
"""

from alembic import op


revision = "114_member_preferred_locale_hi"
down_revision = "113_hide_yui_and_daeun"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_member_preferred_locale", "member", type_="check")
    op.create_check_constraint(
        "ck_member_preferred_locale",
        "member",
        "preferred_locale IS NULL OR preferred_locale IN ('ko-KR', 'en-US', 'ja-JP', 'hi-IN')",
    )


def downgrade() -> None:
    bind = op.get_bind()
    hindi_members = bind.exec_driver_sql(
        "SELECT EXISTS (SELECT 1 FROM member WHERE preferred_locale = 'hi-IN')"
    ).scalar()
    if hindi_members:
        raise RuntimeError("hi-IN preferences must be migrated before downgrade")
    op.drop_constraint("ck_member_preferred_locale", "member", type_="check")
    op.create_check_constraint(
        "ck_member_preferred_locale",
        "member",
        "preferred_locale IS NULL OR preferred_locale IN ('ko-KR', 'en-US', 'ja-JP')",
    )
