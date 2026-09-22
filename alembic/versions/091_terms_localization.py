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
    bind = op.get_bind()
    columns = {
        column["name"] for column in sa.inspect(bind).get_columns("terms_document")
    }
    regional_columns = {"locale", "jurisdiction"}
    existing_regional = columns & regional_columns
    if existing_regional and existing_regional != regional_columns:
        raise RuntimeError(
            "terms_document has a partial localization schema: "
            + ", ".join(sorted(existing_regional))
        )
    if not existing_regional:
        op.add_column(
            "terms_document",
            sa.Column(
                "locale", sa.String(length=20), server_default="ko-KR", nullable=False
            ),
        )
        op.add_column(
            "terms_document",
            sa.Column(
                "jurisdiction",
                sa.String(length=16),
                server_default="KR",
                nullable=False,
            ),
        )

    duplicate = bind.execute(
        sa.text(
            "SELECT EXISTS ("
            "SELECT 1 FROM terms_document "
            "GROUP BY doc_key, version, locale, jurisdiction HAVING count(*) > 1"
            ")"
        )
    ).scalar()
    if duplicate:
        raise RuntimeError("duplicate localized legal document versions must be resolved")

    # 048은 과거 브랜치가 이미 만든 표를 보존 채택할 수 있었다. 그 표의 유니크 이름은
    # 표준 이름과 다르거나 인덱스 형태일 수 있으므로 이름이 아니라 컬럼 묶음으로 찾는다.
    inspector = sa.inspect(bind)
    unique_constraints = inspector.get_unique_constraints("terms_document")
    old_key = {"doc_key", "version"}
    regional_key = {"doc_key", "version", "locale", "jurisdiction"}
    for constraint in unique_constraints:
        if set(constraint.get("column_names") or ()) == old_key:
            op.drop_constraint(constraint["name"], "terms_document", type_="unique")

    indexes = inspector.get_indexes("terms_document")
    for index in indexes:
        if (
            index.get("unique")
            and not index.get("duplicates_constraint")
            and set(index.get("column_names") or ()) == old_key
        ):
            op.drop_index(index["name"], table_name="terms_document")

    if not any(
        set(constraint.get("column_names") or ()) == regional_key
        for constraint in unique_constraints
    ):
        op.create_unique_constraint(
            "uq_terms_doc_version_locale_region",
            "terms_document",
            ["doc_key", "version", "locale", "jurisdiction"],
        )

    index_names = {index["name"] for index in indexes}
    if op.f("ix_terms_document_locale") not in index_names:
        op.create_index(op.f("ix_terms_document_locale"), "terms_document", ["locale"])
    if op.f("ix_terms_document_jurisdiction") not in index_names:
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
