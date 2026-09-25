"""UI 선호 언어에 일본어를 추가한다.

Revision ID: 093_member_preferred_locale_ja
Revises: 092_consent_document_region
Create Date: 2026-09-23
"""

from alembic import op


revision = "093_member_preferred_locale_ja"
down_revision = "092_consent_document_region"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_constraint("ck_member_preferred_locale", "member", type_="check")
    op.create_check_constraint(
        "ck_member_preferred_locale",
        "member",
        "preferred_locale IS NULL OR preferred_locale IN ('ko-KR', 'en-US', 'ja-JP')",
    )


def downgrade() -> None:
    bind = op.get_bind()
    japanese_members = bind.exec_driver_sql(
        "SELECT EXISTS (SELECT 1 FROM member WHERE preferred_locale = 'ja-JP')"
    ).scalar()
    if japanese_members:
        raise RuntimeError("ja-JP preferences must be migrated before downgrade")
    op.drop_constraint("ck_member_preferred_locale", "member", type_="check")
    op.create_check_constraint(
        "ck_member_preferred_locale",
        "member",
        "preferred_locale IS NULL OR preferred_locale IN ('ko-KR', 'en-US')",
    )
