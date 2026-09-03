"""기존 약관 본문을 보존하면서 문서 노출을 종료할 수 있게 한다."""

import sqlalchemy as sa
from alembic import op

revision = "049_terms_document_retirement"
down_revision = "048_terms_document"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    inspector = sa.inspect(connection)
    columns = {column["name"] for column in inspector.get_columns("terms_document")}
    if "retired_at" not in columns:
        # nullable 컬럼 추가뿐이다. 기존 행의 값과 본문은 전혀 변경하지 않는다.
        op.add_column("terms_document", sa.Column("retired_at", sa.Date(), nullable=True))


def downgrade() -> None:
    # 게시 이력과 노출 종료 이력을 법적 증빙으로 보존한다. 수동 데이터 검토 없이
    # 컬럼을 제거하지 않는다.
    pass
