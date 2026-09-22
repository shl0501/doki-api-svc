"""약관 본문을 언어와 적용 법역별로 게시한다.

Revision ID: 091_terms_localization
Revises: 090_action_consent
Create Date: 2026-09-22
"""

import sqlalchemy as sa
from alembic import op


revision = "091_terms_localization"
down_revision = "090_action_consent"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "terms_document",
        sa.Column("locale", sa.String(length=20), server_default="ko-KR", nullable=False),
    )
    op.add_column(
        "terms_document",
        sa.Column("jurisdiction", sa.String(length=16), server_default="KR", nullable=False),
    )
    op.drop_constraint("uq_terms_doc_version", "terms_document", type_="unique")
    op.create_unique_constraint(
        "uq_terms_doc_version_locale_region",
        "terms_document",
        ["doc_key", "version", "locale", "jurisdiction"],
    )
    op.create_index(op.f("ix_terms_document_locale"), "terms_document", ["locale"])
    op.create_index(
        op.f("ix_terms_document_jurisdiction"), "terms_document", ["jurisdiction"]
    )


def downgrade() -> None:
    # 번역·지역별 게시본은 회원 동의의 증빙이다. 컬럼을 지우면 서로 다른 문서가
    # 같은 (doc_key, version)으로 충돌하므로 자동 downgrade를 허용하지 않는다.
    raise RuntimeError("localized legal documents cannot be collapsed without data loss")
