"""add member_device and credit tables

Revision ID: 005_credit
Revises: 004_post_like
Create Date: 2026-06-23

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "005_credit"
down_revision: Union[str, None] = "004_post_like"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "member_device",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("fcm_token", sa.String(length=512), nullable=True),
        sa.Column("device_type", sa.String(length=50), nullable=True),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_member_device_member_id"), "member_device", ["member_id"], unique=False)
    op.create_table(
        "credit_package",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("paid_credit", sa.Integer(), nullable=True),
        sa.Column("bonus_credit", sa.Integer(), nullable=True),
        sa.Column("price", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "user_credit",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("paid_credit", sa.Integer(), nullable=True),
        sa.Column("free_credit", sa.Integer(), nullable=True),
        sa.Column("total_credit", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_user_credit_user_id"), "user_credit", ["user_id"], unique=False)
    op.create_table(
        "payment",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("credit_package_id", sa.BigInteger(), nullable=False),
        sa.Column("order_no", sa.String(length=100), nullable=True),
        sa.Column("provider", sa.String(length=50), nullable=True),
        sa.Column("provider_payment_id", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=True),
        sa.Column("currency", sa.String(length=10), nullable=True),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.ForeignKeyConstraint(["credit_package_id"], ["credit_package.id"]),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_payment_credit_package_id"), "payment", ["credit_package_id"], unique=False)
    op.create_index(op.f("ix_payment_member_id"), "payment", ["member_id"], unique=False)
    op.create_table(
        "credit_lot",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("user_credit_id", sa.BigInteger(), nullable=False),
        sa.Column("credit_type", sa.String(length=50), nullable=True),
        sa.Column("initial_amount", sa.Integer(), nullable=True),
        sa.Column("remaining_amount", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["user_credit_id"], ["user_credit.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_credit_lot_user_credit_id"), "credit_lot", ["user_credit_id"], unique=False)
    op.create_table(
        "credit_history",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("user_credit_id", sa.BigInteger(), nullable=False),
        sa.Column("transaction_type", sa.String(length=50), nullable=True),
        sa.Column("change_amount", sa.Integer(), nullable=True),
        sa.Column("paid_amount", sa.Integer(), nullable=True),
        sa.Column("free_amount", sa.Integer(), nullable=True),
        sa.Column("paid_balance_after", sa.Integer(), nullable=True),
        sa.Column("free_balance_after", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_credit_id"], ["user_credit.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_credit_history_member_id"), "credit_history", ["member_id"], unique=False)
    op.create_index(
        op.f("ix_credit_history_user_credit_id"), "credit_history", ["user_credit_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_credit_history_user_credit_id"), table_name="credit_history")
    op.drop_index(op.f("ix_credit_history_member_id"), table_name="credit_history")
    op.drop_table("credit_history")
    op.drop_index(op.f("ix_credit_lot_user_credit_id"), table_name="credit_lot")
    op.drop_table("credit_lot")
    op.drop_index(op.f("ix_payment_member_id"), table_name="payment")
    op.drop_index(op.f("ix_payment_credit_package_id"), table_name="payment")
    op.drop_table("payment")
    op.drop_index(op.f("ix_user_credit_user_id"), table_name="user_credit")
    op.drop_table("user_credit")
    op.drop_table("credit_package")
    op.drop_index(op.f("ix_member_device_member_id"), table_name="member_device")
    op.drop_table("member_device")
