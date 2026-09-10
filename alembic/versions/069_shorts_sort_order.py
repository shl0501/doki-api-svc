"""쇼츠 노출 순서를 손으로 정할 수 있게 한다.

지금까지 피드 순서는 `id` 내림차순, 즉 **넣은 순서의 역순**이었다. 그래서 새로 올린
편이 항상 맨 앞에 오고, 보여 주고 싶은 편을 앞에 두려면 다시 넣는 수밖에 없었다.

`sort_order` 를 더해 순서를 id 와 분리한다. **큰 값이 먼저** 나오고, 같으면 예전처럼
최신순이다.

기본값을 0 으로 두는 것이 이 마이그레이션의 핵심이다. 모든 기존 행이 0 이므로 정렬은
곧바로 `id` 내림차순으로 떨어지고, **손대기 전까지 지금 순서가 그대로 유지된다.**
컬럼을 더하는 것만으로 피드가 뒤집히면 안 된다.

되돌리기: `alembic downgrade 068_member_identity` 로 컬럼이 사라지고 순서는 최신순으로
돌아간다. 정해 둔 순서는 잃는다.
"""

import sqlalchemy as sa
from alembic import op

revision = "069_shorts_sort_order"
down_revision = "068_member_identity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "sort_order" in {c["name"] for c in inspector.get_columns("shorts")}:
        return

    op.add_column(
        "shorts",
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0"),
    )
    # 목록 정렬과 커서가 이 순서로 훑는다. 없으면 매 페이지가 전체 정렬을 다시 한다.
    op.create_index(
        "ix_shorts_sort_order_id", "shorts", [sa.text("sort_order DESC"), sa.text("id DESC")]
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if "ix_shorts_sort_order_id" in {i["name"] for i in inspector.get_indexes("shorts")}:
        op.drop_index("ix_shorts_sort_order_id", table_name="shorts")
    if "sort_order" in {c["name"] for c in inspector.get_columns("shorts")}:
        op.drop_column("shorts", "sort_order")
