"""동의 증빙에 실제로 제시한 문서 언어와 적용 법역을 보존한다.

Revision ID: 092_consent_document_region
Revises: 091_terms_localization
Create Date: 2026-09-22
"""

import sqlalchemy as sa
from alembic import op


revision = "092_consent_document_region"
down_revision = "091_terms_localization"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("member_consent", sa.Column("terms_locale", sa.String(20)))
    op.add_column("member_consent", sa.Column("terms_jurisdiction", sa.String(16)))
    op.add_column("member_consent_history", sa.Column("terms_locale", sa.String(20)))
    op.add_column(
        "member_consent_history", sa.Column("terms_jurisdiction", sa.String(16))
    )


def downgrade() -> None:
    # 아직 지역 증빙을 기록한 회원이 없을 때만 옛 스키마로 돌아간다. 한 건이라도 있으면
    # 어떤 문서를 제시했는지 잃으므로 자동 downgrade를 거부한다.
    bind = op.get_bind()
    recorded = bind.execute(
        sa.text(
            "SELECT EXISTS ("
            "SELECT 1 FROM member_consent "
            "WHERE terms_locale IS NOT NULL OR terms_jurisdiction IS NOT NULL "
            "UNION ALL "
            "SELECT 1 FROM member_consent_history "
            "WHERE terms_locale IS NOT NULL OR terms_jurisdiction IS NOT NULL"
            ")"
        )
    ).scalar()
    if recorded:
        raise RuntimeError("consent document locale cannot be removed without data loss")

    op.drop_column("member_consent_history", "terms_jurisdiction")
    op.drop_column("member_consent_history", "terms_locale")
    op.drop_column("member_consent", "terms_jurisdiction")
    op.drop_column("member_consent", "terms_locale")
