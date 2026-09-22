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
    # 어떤 번역본·법역 문서에 동의했는지는 감사 증빙이므로 자동 삭제하지 않는다.
    raise RuntimeError("consent document locale cannot be removed without data loss")
