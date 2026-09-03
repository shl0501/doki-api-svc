"""약관·개인정보처리방침 문서를 버전별로 보존한다."""

import sqlalchemy as sa
from alembic import op

revision = "048_terms_document"
down_revision = "047_member_consent"
branch_labels = None
depends_on = None


_REQUIRED_COLUMNS = {
    "id",
    "doc_key",
    "version",
    "title",
    "body",
    "is_required",
    "effective_at",
    "created_at",
}


def upgrade() -> None:
    connection = op.get_bind()
    inspector = sa.inspect(connection)

    # test/test2 브랜치의 예전 migration이 운영 DB에만 적용된 경우가 있을 수 있다.
    # 그 테이블을 삭제하거나 다시 만들지 않고, 호환되는 구조면 그대로 채택한다.
    if inspector.has_table("terms_document"):
        existing = {column["name"] for column in inspector.get_columns("terms_document")}
        missing = _REQUIRED_COLUMNS - existing
        if missing:
            raise RuntimeError(
                "existing terms_document is incompatible; missing columns: "
                + ", ".join(sorted(missing))
            )
        # test/test2 브랜치의 예전 표에는 전체 동의 묶음 버전이 없었다. 기존 행은
        # v1으로 보존하고 컬럼만 더한다. UPDATE·DELETE·DROP은 하지 않는다.
        if "consent_version" not in existing:
            op.add_column(
                "terms_document",
                sa.Column(
                    "consent_version",
                    sa.SmallInteger(),
                    nullable=False,
                    server_default="1",
                ),
            )
            op.create_check_constraint(
                "ck_terms_document_consent_version_positive",
                "terms_document",
                "consent_version > 0",
            )
        return

    op.create_table(
        "terms_document",
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column("doc_key", sa.String(50), nullable=False),
        sa.Column("version", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("consent_version", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("is_required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("effective_at", sa.Date(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("doc_key", "version", name="uq_terms_doc_version"),
        sa.CheckConstraint("version > 0", name="ck_terms_document_version_positive"),
        sa.CheckConstraint(
            "consent_version > 0", name="ck_terms_document_consent_version_positive"
        ),
    )
    op.create_index("ix_terms_document_doc_key", "terms_document", ["doc_key"])


def downgrade() -> None:
    # 게시했던 법적 문서와 그 버전은 downgrade로도 삭제하지 않는다.
    # 스키마 롤백이 필요하면 보존·백업 범위를 확인한 별도 수동 절차를 사용한다.
    pass
