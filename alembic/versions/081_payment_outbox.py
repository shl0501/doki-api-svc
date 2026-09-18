"""결제 준비 복구 상태와 외부 알림 outbox를 추가한다.

포트원 사전등록과 우리 DB commit은 하나의 ACID transaction으로 묶을 수 없다. 그래서
주문 행에 준비 상태·재시도 lease를 남겨 중간 장애를 복구하고, 결제 확정과 메일 발송
요청은 같은 DB transaction에서 ``outbox_event``로 기록한다.

실제 메일 전송은 transaction 밖의 worker가 수행한다. worker가 죽으면
``locked_until``이 지난 작업을 다른 worker가 다시 claim한다.
"""

import sqlalchemy as sa
from alembic import op


revision = "081_payment_outbox"
down_revision = "080_merge_paid_content_heads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("payment", sa.Column("idempotency_key", sa.String(64), nullable=True))
    op.add_column("payment", sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "payment",
        sa.Column(
            "prepare_attempt_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "payment", sa.Column("prepare_available_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("payment", sa.Column("prepare_claim_token", sa.Uuid(), nullable=True))
    op.add_column(
        "payment", sa.Column("prepare_claim_until", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "payment", sa.Column("prepare_last_error_code", sa.String(64), nullable=True)
    )
    op.add_column(
        "payment", sa.Column("portone_pre_registered_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_index(
        "uq_payment_member_idempotency_key",
        "payment",
        ["member_id", "idempotency_key"],
        unique=True,
    )
    op.create_index(
        "ix_payment_prepare_due",
        "payment",
        ["prepare_available_at", "id"],
        unique=False,
    )

    op.create_table(
        "outbox_event",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("event_type", sa.String(100), nullable=False),
        sa.Column("aggregate_type", sa.String(50), nullable=False),
        sa.Column("aggregate_id", sa.BigInteger(), nullable=False),
        sa.Column("deduplication_key", sa.String(200), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="PENDING"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("lease_token", sa.Uuid(), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("provider_message_id", sa.String(255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('PENDING','PROCESSING','SENT','DEAD')",
            name="ck_outbox_event_status",
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_outbox_event_attempts"),
        sa.CheckConstraint(
            "(lease_token IS NULL AND locked_until IS NULL) OR "
            "(lease_token IS NOT NULL AND locked_until IS NOT NULL)",
            name="ck_outbox_event_lease",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("deduplication_key", name="uq_outbox_event_deduplication_key"),
    )
    op.create_index(
        "ix_outbox_event_due",
        "outbox_event",
        ["status", "available_at", "id"],
        unique=False,
    )
    op.create_index(
        "ix_outbox_event_expired_lease",
        "outbox_event",
        ["status", "locked_until", "id"],
        unique=False,
    )


def downgrade() -> None:
    bind = op.get_bind()
    pending = bind.execute(
        sa.text(
            "SELECT count(*) FROM outbox_event "
            "WHERE status IN ('PENDING', 'PROCESSING')"
        )
    ).scalar_one()
    preparing = bind.execute(
        sa.text("SELECT count(*) FROM payment WHERE status = 'PREPARING'")
    ).scalar_one()
    if pending or preparing:
        raise RuntimeError(
            "refusing payment outbox downgrade with pending delivery or preparing payment"
        )

    op.drop_index("ix_outbox_event_expired_lease", table_name="outbox_event")
    op.drop_index("ix_outbox_event_due", table_name="outbox_event")
    op.drop_table("outbox_event")

    op.drop_index("ix_payment_prepare_due", table_name="payment")
    op.drop_index("uq_payment_member_idempotency_key", table_name="payment")
    op.drop_column("payment", "portone_pre_registered_at")
    op.drop_column("payment", "prepare_last_error_code")
    op.drop_column("payment", "prepare_claim_until")
    op.drop_column("payment", "prepare_claim_token")
    op.drop_column("payment", "prepare_available_at")
    op.drop_column("payment", "prepare_attempt_count")
    op.drop_column("payment", "expires_at")
    op.drop_column("payment", "idempotency_key")
