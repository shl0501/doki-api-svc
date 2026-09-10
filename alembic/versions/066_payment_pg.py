"""PG 연동 — payment 확장, billing_key·payment_webhook 신설.

payment 표는 ERD 초기부터 있었지만 PG 를 붙인 적이 없어 승인·취소를 적을 칸이
없었다. 여기서 그 칸을 채운다.

**여기에 PG 고유의 것은 없다.** 처음에는 나이스페이용으로 만들었지만 포트원으로
갈아타면서 컬럼이 하나도 바뀌지 않았다 — 주문번호·거래 id·상태·금액·취소 누계는
어느 PG 를 붙여도 같은 모양이다. 그래서 리비전 이름에서 PG 이름을 뺐다. 다음에 PG 를
또 바꿔도 이 마이그레이션은 그대로 둔다.

`order_no` 에 유일 제약을 새로 건다. 기존 행에 중복이 있으면 마이그레이션이
멈추는데, 그때는 데이터를 먼저 정리해야 한다 — 중복 주문번호를 남긴 채 유일
제약만 우회하면 결제 멱등성이 사라진다.

되돌리기: `alembic downgrade 051_notice_config` 로 두 표와 추가 컬럼이 사라진다.
결제 이력이 그 컬럼들에 들어 있으므로 운영에서 되돌릴 때는 먼저 payment 를 덤프한다.
"""

import sqlalchemy as sa
from alembic import op

revision = "066_payment_pg"
down_revision = "065_turn_reconcile_schedule"
branch_labels = None
depends_on = None

# (컬럼명, 타입) — 이미 있으면 건너뛴다. 운영 DB 가 배포 스냅샷 레포에서 먼저
# 일부를 받았을 수 있어, 있는지 보고 붙인다.
NEW_PAYMENT_COLUMNS = (
    ("pay_method", sa.String(30)),
    ("goods_name", sa.String(100)),
    ("billing_key_id", sa.BigInteger()),
    ("granted_paid_credit", sa.Integer()),
    ("granted_bonus_credit", sa.Integer()),
    ("cancelled_amount", sa.Integer()),
    ("receipt_url", sa.String(500)),
    # 포트원 오류 타입은 긴 대문자 문자열이다
    # (`CANCELLABLE_AMOUNT_CONSISTENCY_BROKEN` 이 37자). 10자로 두면 잘린다.
    ("result_code", sa.String(50)),
    ("result_msg", sa.String(255)),
    ("raw_response", sa.Text()),
    ("approved_at", sa.DateTime(timezone=True)),
    ("cancelled_at", sa.DateTime(timezone=True)),
    ("updated_at", sa.DateTime(timezone=True)),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())

    # `sa.Table(...).create(checkfirst=True)` 를 쓰지 않는다 — 별도 MetaData 라
    # member 를 못 찾아 외래키를 만들 수 없다(051 은 외래키가 없어 그 방식이 통했다).
    # 대신 inspector 로 존재를 확인하고 alembic 의 create_table 을 쓴다.
    if "billing_key" not in tables:
        op.create_table(
            "billing_key",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("member_id", sa.BigInteger(), nullable=False),
            sa.Column("bid", sa.String(255), nullable=False),
            sa.Column("card_code", sa.String(10)),
            sa.Column("card_name", sa.String(50)),
            sa.Column("masked_card_no", sa.String(30)),
            sa.Column("status", sa.String(20), nullable=False, server_default="active"),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.Column("expired_at", sa.DateTime(timezone=True)),
            sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_billing_key_member_id", "billing_key", ["member_id"])
        op.create_index("uq_billing_key_bid", "billing_key", ["bid"], unique=True)

    if "payment_webhook" not in tables:
        op.create_table(
            "payment_webhook",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("tid", sa.String(255), nullable=False),
            sa.Column("order_id", sa.String(100)),
            sa.Column("status", sa.String(50), nullable=False),
            sa.Column("payload", sa.Text()),
            sa.Column("verified", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("applied", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column(
                "received_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_payment_webhook_order_id", "payment_webhook", ["order_id"])
        op.create_index(
            "uq_payment_webhook_tid_status",
            "payment_webhook",
            ["tid", "status"],
            unique=True,
        )

    existing = {column["name"] for column in inspector.get_columns("payment")}
    for name, type_ in NEW_PAYMENT_COLUMNS:
        if name not in existing:
            op.add_column("payment", sa.Column(name, type_, nullable=True))

    if "billing_key_id" not in existing:
        op.create_foreign_key(
            "fk_payment_billing_key",
            "payment",
            "billing_key",
            ["billing_key_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_index("ix_payment_billing_key_id", "payment", ["billing_key_id"])

    indexes = {index["name"] for index in inspector.get_indexes("payment")}
    if "uq_payment_order_no" not in indexes:
        op.create_index("uq_payment_order_no", "payment", ["order_no"], unique=True)
    if "uq_payment_provider_tid" not in indexes:
        op.create_index(
            "uq_payment_provider_tid",
            "payment",
            ["provider", "provider_payment_id"],
            unique=True,
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    indexes = {index["name"] for index in inspector.get_indexes("payment")}
    for name in ("uq_payment_provider_tid", "uq_payment_order_no", "ix_payment_billing_key_id"):
        if name in indexes:
            op.drop_index(name, table_name="payment")

    foreign_keys = {fk.get("name") for fk in inspector.get_foreign_keys("payment")}
    if "fk_payment_billing_key" in foreign_keys:
        op.drop_constraint("fk_payment_billing_key", "payment", type_="foreignkey")

    existing = {column["name"] for column in inspector.get_columns("payment")}
    for name, _ in NEW_PAYMENT_COLUMNS:
        if name in existing:
            op.drop_column("payment", name)

    op.drop_table("payment_webhook")
    op.drop_table("billing_key")
