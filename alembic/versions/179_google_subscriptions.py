"""구독 상품·거래 표만 추가한다. 판매는 기본 비활성이고 기존 결제/잔액은 변경하지 않는다."""
from alembic import op
import sqlalchemy as sa

revision = "179_google_subscriptions"
down_revision = "178_subscription_call_allowance"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("subscription_account",
        sa.Column("party_id", sa.BigInteger(), sa.ForeignKey("party.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("account_id", sa.String(64), nullable=False, unique=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table("subscription_plan",
        sa.Column("product_id", sa.String(64), primary_key=True),
        sa.Column("title", sa.String(100), nullable=False),
        sa.Column("base_plan_id", sa.String(64), nullable=False),
        sa.Column("daily_messages", sa.Integer(), nullable=False),
        sa.Column("daily_seconds", sa.Integer(), nullable=False),
        sa.Column("credit_package_id", sa.BigInteger(), sa.ForeignKey("credit_package.id"), nullable=False),
        sa.Column("sales_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.CheckConstraint("daily_messages > 0 AND daily_messages <= 1000", name="ck_subscription_messages"),
        sa.CheckConstraint("daily_seconds > 0 AND daily_seconds <= 86400", name="ck_subscription_seconds"),
    )
    op.create_table("google_subscription",
        sa.Column("token_key", sa.String(64), primary_key=True),
        sa.Column("party_id", sa.BigInteger(), sa.ForeignKey("party.id", ondelete="CASCADE"), nullable=False),
        sa.Column("purchase_token", sa.Text(), nullable=False),
        sa.Column("product_id", sa.String(64), sa.ForeignKey("subscription_plan.product_id"), nullable=False),
        sa.Column("state", sa.String(64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("latest_order_key", sa.String(64)),
        sa.Column("auto_renewing", sa.Boolean(), nullable=False),
        sa.Column("superseded", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("acknowledged", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_google_subscription_party_id", "google_subscription", ["party_id"])
    op.create_index("ix_google_subscription_checked_at", "google_subscription", ["checked_at"])
    op.create_table("subscription_period",
        sa.Column("order_key", sa.String(64), primary_key=True),
        sa.Column("token_key", sa.String(64), sa.ForeignKey("google_subscription.token_key", ondelete="CASCADE"), nullable=False),
        sa.Column("payment_id", sa.BigInteger(), sa.ForeignKey("payment.id", ondelete="CASCADE"), nullable=False, unique=True),
        sa.Column("daily_messages", sa.Integer(), nullable=False),
        sa.Column("daily_seconds", sa.Integer(), nullable=False),
    )
    op.create_index("ix_subscription_period_token_key", "subscription_period", ["token_key"])
    op.create_table("subscription_voided_order",
        sa.Column("order_key", sa.String(64), primary_key=True),
        sa.Column("token_key", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_subscription_voided_order_token_key", "subscription_voided_order", ["token_key"])
    op.create_table("subscription_terms_acceptance",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("party_id", sa.BigInteger(), sa.ForeignKey("party.id", ondelete="CASCADE"), nullable=False),
        sa.Column("product_id", sa.String(64), sa.ForeignKey("subscription_plan.product_id"), nullable=False),
        sa.Column("terms_document_id", sa.BigInteger(), sa.ForeignKey("terms_document.id"), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_subscription_terms_acceptance_party_id", "subscription_terms_acceptance", ["party_id"])
    # Catalog provisioning runs separately after the existing content seed has loaded.
    # Keeping this migration schema-only avoids taking IDs owned by credit-pack seed data.


# contract-step: only empty subscription tables and unreferenced catalog packages may be removed; application rollback preserves populated tables.
def downgrade():
    bind = op.get_bind()
    for name in ("google_subscription", "subscription_period", "subscription_voided_order", "subscription_account", "subscription_terms_acceptance"):
        if bind.execute(sa.text(f"SELECT 1 FROM {name} LIMIT 1")).first():
            raise RuntimeError("Subscription records exist; roll back application code only")
    # 결제에서 상품을 참조하면 상품과 패키지의 연결도 보존한다.
    if bind.execute(sa.text("SELECT 1 FROM payment WHERE credit_package_id IN (SELECT credit_package_id FROM subscription_plan) LIMIT 1")).first():
        raise RuntimeError("Subscription payment records exist")
    packages = list(bind.execute(sa.text("SELECT credit_package_id FROM subscription_plan")).scalars())
    op.drop_table("subscription_terms_acceptance")
    op.drop_table("subscription_voided_order")
    op.drop_table("subscription_period")
    op.drop_table("google_subscription")
    op.drop_table("subscription_plan")
    op.drop_table("subscription_account")
    for package in packages:
        bind.execute(sa.text("DELETE FROM credit_package WHERE id = :id"), {"id": package})
