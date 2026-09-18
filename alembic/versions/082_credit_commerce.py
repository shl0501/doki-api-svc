"""Add credit products, lot audit movements, purchases, and shorts entitlements.

Revision ID: 082_credit_commerce
Revises: 081_payment_outbox
"""

import sqlalchemy as sa
from alembic import op


revision = "082_credit_commerce"
down_revision = "081_payment_outbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # NULL 잔액은 기존 서비스가 0으로 해석했다. 먼저 같은 의미로 정규화한 뒤 DB가
    # 이후의 불일치와 음수를 직접 거부하게 한다.
    op.execute(
        "UPDATE user_credit SET total_credit = COALESCE(total_credit, "
        "COALESCE(paid_credit, 0) + COALESCE(free_credit, 0)), "
        "paid_credit = COALESCE(paid_credit, 0), free_credit = COALESCE(free_credit, 0)"
    )
    op.execute(
        "UPDATE credit_lot SET initial_amount = COALESCE(initial_amount, 0), "
        "remaining_amount = COALESCE(remaining_amount, 0)"
    )
    op.execute(
        """
        DO $$ BEGIN
          IF EXISTS (
            SELECT 1 FROM user_credit
             WHERE paid_credit < 0 OR free_credit < 0 OR total_credit < 0
                OR total_credit <> paid_credit + free_credit
          ) THEN
            RAISE EXCEPTION 'credit commerce migration refused: inconsistent user_credit';
          END IF;
          IF EXISTS (
            SELECT 1 FROM credit_lot
             WHERE credit_type IS NULL OR credit_type NOT IN ('paid','free')
                OR initial_amount < 0 OR remaining_amount < 0
                OR remaining_amount > initial_amount
          ) THEN
            RAISE EXCEPTION 'credit commerce migration refused: inconsistent credit_lot';
          END IF;
          IF EXISTS (
            SELECT 1 FROM shorts
             WHERE access_tier = 'paid' AND (unlock_cost IS NULL OR unlock_cost <= 0)
          ) THEN
            RAISE EXCEPTION 'credit commerce migration refused: paid shorts needs positive unlock_cost';
          END IF;
        END $$
        """
    )
    for column in ("paid_credit", "free_credit", "total_credit"):
        op.alter_column("user_credit", column, existing_type=sa.Integer(), nullable=False)
    for column in ("credit_type", "initial_amount", "remaining_amount"):
        op.alter_column(
            "credit_lot",
            column,
            existing_type=sa.String(50) if column == "credit_type" else sa.Integer(),
            nullable=False,
        )
    op.create_check_constraint(
        "ck_user_credit_nonnegative",
        "user_credit",
        "paid_credit >= 0 AND free_credit >= 0 AND total_credit >= 0",
    )
    op.create_check_constraint(
        "ck_user_credit_total_matches",
        "user_credit",
        "total_credit = paid_credit + free_credit",
    )
    op.create_check_constraint(
        "ck_credit_lot_type", "credit_lot", "credit_type IN ('paid','free')"
    )
    op.create_check_constraint(
        "ck_credit_lot_amounts",
        "credit_lot",
        "initial_amount >= 0 AND remaining_amount >= 0 AND remaining_amount <= initial_amount",
    )

    op.add_column("credit_history", sa.Column("reason", sa.String(255), nullable=True))
    op.add_column("credit_history", sa.Column("reference_type", sa.String(50), nullable=True))
    op.add_column("credit_history", sa.Column("reference_id", sa.BigInteger(), nullable=True))
    op.add_column("credit_history", sa.Column("idempotency_key", sa.String(100), nullable=True))
    op.add_column(
        "credit_history",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index(
        "uq_credit_history_member_idempotency",
        "credit_history",
        ["member_id", "idempotency_key"],
        unique=True,
    )

    op.create_table(
        "credit_lot_movement",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("credit_history_id", sa.BigInteger(), nullable=False),
        sa.Column("credit_lot_id", sa.BigInteger(), nullable=False),
        sa.Column("amount_delta", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("amount_delta <> 0", name="ck_credit_lot_movement_nonzero"),
        sa.ForeignKeyConstraint(["credit_history_id"], ["credit_history.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["credit_lot_id"], ["credit_lot.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("credit_history_id", "credit_lot_id", name="uq_credit_lot_movement"),
    )
    op.create_index("ix_credit_lot_movement_credit_history_id", "credit_lot_movement", ["credit_history_id"])
    op.create_index("ix_credit_lot_movement_credit_lot_id", "credit_lot_movement", ["credit_lot_id"])

    op.create_table(
        "product",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(100), nullable=False),
        sa.Column("product_type", sa.String(30), nullable=False, server_default="shorts"),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("credit_price", sa.Integer(), nullable=False),
        sa.Column("price_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("available_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("available_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("credit_price > 0", name="ck_product_credit_price"),
        sa.CheckConstraint("price_version > 0", name="ck_product_price_version"),
        sa.CheckConstraint(
            "available_to IS NULL OR available_from IS NULL OR available_to > available_from",
            name="ck_product_sale_window",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    op.create_table(
        "product_shorts",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("shorts_id", sa.BigInteger(), nullable=False),
        sa.Column("is_primary_offer", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.ForeignKeyConstraint(["product_id"], ["product.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["shorts_id"], ["shorts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("product_id", "shorts_id", name="uq_product_shorts_pair"),
    )
    op.create_index("ix_product_shorts_product_id", "product_shorts", ["product_id"])
    op.create_index("ix_product_shorts_shorts_id", "product_shorts", ["shorts_id"])
    op.create_index(
        "uq_product_shorts_primary_offer",
        "product_shorts",
        ["shorts_id"],
        unique=True,
        postgresql_where=sa.text("is_primary_offer"),
    )

    # 기존 paid 쇼츠를 잠그자마자 살 방법이 사라지지 않도록 1편짜리 상품으로 승격한다.
    op.execute(
        """
        INSERT INTO product (code, product_type, name, credit_price, price_version, is_active)
        SELECT 'legacy-shorts-' || id, 'shorts', '쇼츠 #' || id, unlock_cost, 1, true
          FROM shorts WHERE access_tier = 'paid'
        """
    )
    op.execute(
        """
        INSERT INTO product_shorts (product_id, shorts_id, is_primary_offer)
        SELECT p.id, s.id, true
          FROM shorts s JOIN product p ON p.code = 'legacy-shorts-' || s.id
         WHERE s.access_tier = 'paid'
        """
    )

    op.create_table(
        "member_product_purchase",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("product_id", sa.BigInteger(), nullable=False),
        sa.Column("credit_history_id", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="COMPLETED"),
        sa.Column("product_code", sa.String(100), nullable=False),
        sa.Column("product_name", sa.String(200), nullable=False),
        sa.Column("credit_price", sa.Integer(), nullable=False),
        sa.Column("price_version", sa.Integer(), nullable=False),
        sa.Column("spent_paid_credit", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("spent_free_credit", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("purchased_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("refunded_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('COMPLETED','REFUNDED')", name="ck_member_product_purchase_status"),
        sa.CheckConstraint("credit_price > 0", name="ck_purchase_credit_price"),
        sa.CheckConstraint("price_version > 0", name="ck_purchase_price_version"),
        sa.CheckConstraint("spent_paid_credit >= 0 AND spent_free_credit >= 0", name="ck_purchase_spent_credit"),
        sa.CheckConstraint("spent_paid_credit + spent_free_credit = credit_price", name="ck_purchase_spent_matches_price"),
        sa.ForeignKeyConstraint(["credit_history_id"], ["credit_history.id"]),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["product_id"], ["product.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("credit_history_id"),
        sa.UniqueConstraint("member_id", "idempotency_key", name="uq_purchase_member_idempotency"),
    )
    op.create_index("ix_member_product_purchase_member_id", "member_product_purchase", ["member_id"])
    op.create_index("ix_member_product_purchase_product_id", "member_product_purchase", ["product_id"])
    op.create_index(
        "ix_purchase_member_product_status",
        "member_product_purchase",
        ["member_id", "product_id", "status"],
    )
    op.create_table(
        "member_shorts_entitlement",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("shorts_id", sa.BigInteger(), nullable=False),
        sa.Column("purchase_id", sa.BigInteger(), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["purchase_id"], ["member_product_purchase.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["shorts_id"], ["shorts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("member_id", "shorts_id", name="uq_member_shorts_entitlement"),
    )
    op.create_index("ix_member_shorts_entitlement_member_id", "member_shorts_entitlement", ["member_id"])
    op.create_index("ix_member_shorts_entitlement_shorts_id", "member_shorts_entitlement", ["shorts_id"])
    op.create_index("ix_member_shorts_entitlement_purchase_id", "member_shorts_entitlement", ["purchase_id"])


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM member_product_purchase LIMIT 1")).first():
        raise RuntimeError("refusing credit commerce downgrade: purchases exist")
    if bind.execute(sa.text("SELECT 1 FROM credit_lot_movement LIMIT 1")).first():
        raise RuntimeError("refusing credit commerce downgrade: lot movements exist")
    op.drop_table("member_shorts_entitlement")
    op.drop_table("member_product_purchase")
    op.drop_index("uq_product_shorts_primary_offer", table_name="product_shorts")
    op.drop_table("product_shorts")
    op.drop_table("product")
    op.drop_table("credit_lot_movement")
    op.drop_index("uq_credit_history_member_idempotency", table_name="credit_history")
    for column in ("created_at", "idempotency_key", "reference_id", "reference_type", "reason"):
        op.drop_column("credit_history", column)
    op.drop_constraint("ck_credit_lot_amounts", "credit_lot", type_="check")
    op.drop_constraint("ck_credit_lot_type", "credit_lot", type_="check")
    op.drop_constraint("ck_user_credit_total_matches", "user_credit", type_="check")
    op.drop_constraint("ck_user_credit_nonnegative", "user_credit", type_="check")
    for column in ("credit_type", "initial_amount", "remaining_amount"):
        op.alter_column(
            "credit_lot",
            column,
            existing_type=sa.String(50) if column == "credit_type" else sa.Integer(),
            nullable=True,
        )
    for column in ("paid_credit", "free_credit", "total_credit"):
        op.alter_column("user_credit", column, existing_type=sa.Integer(), nullable=True)
