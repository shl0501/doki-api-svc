"""구독 통화 이용권을 크레딧과 분리한다. 빈 테이블만 추가하고 기존 회원에게 지급하지 않는다.

Revision ID: 178_subscription_call_allowance
Revises: 177_redesign_switches_off
"""
from alembic import op
import sqlalchemy as sa

revision = "178_subscription_call_allowance"
down_revision = "177_redesign_switches_off"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "member_call_allowance",
        sa.Column("member_id", sa.BigInteger(), sa.ForeignKey("member.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("plan_code", sa.String(64), nullable=False),
        sa.Column("period_reference", sa.String(255), nullable=False, unique=True),
        sa.Column("daily_messages", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("daily_seconds", sa.Integer(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("daily_seconds > 0 AND daily_seconds <= 86400", name="ck_call_allowance_daily_seconds"),
        sa.CheckConstraint("valid_until > valid_from", name="ck_call_allowance_period"),
    )
    op.create_table(
        "call_allowance_debit",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("member_id", sa.BigInteger(), sa.ForeignKey("member.id", ondelete="CASCADE"), nullable=False),
        sa.Column("call_id", sa.BigInteger(), sa.ForeignKey("video_chatting.id", ondelete="SET NULL")),
        sa.Column("period_reference", sa.String(255), nullable=False),
        sa.Column("usage_day", sa.Date(), nullable=False),
        sa.Column("seconds", sa.Integer(), nullable=False),
        sa.Column("reserved_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reserved_until", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("call_id", "reserved_from", name="uq_call_allowance_slot"),
        sa.CheckConstraint("seconds > 0 AND seconds <= 60", name="ck_call_allowance_debit_seconds"),
    )
    op.create_index("ix_call_allowance_member_day", "call_allowance_debit", ["member_id", "usage_day"])
    op.create_index("ix_call_allowance_debit_call_id", "call_allowance_debit", ["call_id"])
    op.create_table(
        "call_credit_consent",
        sa.Column("call_id", sa.BigInteger(), sa.ForeignKey("video_chatting.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("per_minute", sa.Integer(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("per_minute > 0", name="ck_call_consent_price"),
    )


    op.create_table(
        "message_allowance_debit",
        sa.Column("key", sa.String(100), primary_key=True),
        sa.Column("member_id", sa.BigInteger(), sa.ForeignKey("member.id", ondelete="CASCADE"), nullable=False),
        sa.Column("usage_day", sa.Date(), nullable=False),
        sa.Column("refunded", sa.Boolean(), nullable=False),
    )
    op.create_index("ix_message_allowance_member_day", "message_allowance_debit", ["member_id", "usage_day"])


# contract-step: downgrade is restricted to empty allowance tables; roll back application code when usage exists.
def downgrade():
    # 배포 롤백 때문에 회원의 잔여 혜택·사용 원장을 지우지 않는다.
    bind = op.get_bind()
    for name in ("member_call_allowance", "call_allowance_debit", "call_credit_consent", "message_allowance_debit"):
        if bind.execute(sa.text(f"SELECT 1 FROM {name} LIMIT 1")).first():
            raise RuntimeError("Subscription call allowance records exist; preserve them and roll back application code only")
    op.drop_table("message_allowance_debit")
    op.drop_table("call_credit_consent")
    op.drop_table("call_allowance_debit")
    op.drop_table("member_call_allowance")
