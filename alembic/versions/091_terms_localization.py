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
    # 기본 한국 게시본만 있으면 옛 유니크 키로 안전하게 돌아갈 수 있다. 다른 언어·법역
    # 게시본이 하나라도 있으면 컬럼 삭제가 실제 법적 문서를 잃으므로 중단한다.
    bind = op.get_bind()
    localized = bind.execute(
        sa.text(
            "SELECT EXISTS ("
            "SELECT 1 FROM terms_document "
            "WHERE locale <> 'ko-KR' OR jurisdiction <> 'KR'"
            ")"
        )
    ).scalar()
    if localized:
        raise RuntimeError(
            "localized legal documents cannot be collapsed without data loss"
        )

    op.drop_index(op.f("ix_terms_document_jurisdiction"), table_name="terms_document")
    op.drop_index(op.f("ix_terms_document_locale"), table_name="terms_document")
    op.drop_constraint(
        "uq_terms_doc_version_locale_region", "terms_document", type_="unique"
    )
    op.create_unique_constraint(
        "uq_terms_doc_version", "terms_document", ["doc_key", "version"]
    )
    op.drop_column("terms_document", "jurisdiction")
    op.drop_column("terms_document", "locale")
