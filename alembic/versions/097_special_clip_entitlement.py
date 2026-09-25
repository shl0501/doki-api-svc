"""Add credit-backed permanent entitlement for paid special clips.

Revision ID: 097_special_clip_entitlement
Revises: 096_member_preferred_locale_ja
Create Date: 2026-09-25
"""

import sqlalchemy as sa
from alembic import op


revision = "097_special_clip_entitlement"
down_revision = "096_member_preferred_locale_ja"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "member_special_clip_entitlement",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("character_clip_id", sa.BigInteger(), nullable=True),
        sa.Column("character_action_id", sa.BigInteger(), nullable=True),
        sa.Column("credit_history_id", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("credit_price", sa.Integer(), nullable=False),
        sa.Column("spent_paid_credit", sa.Integer(), nullable=False),
        sa.Column("spent_free_credit", sa.Integer(), nullable=False),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "(character_clip_id IS NOT NULL AND character_action_id IS NULL) OR "
            "(character_clip_id IS NULL AND character_action_id IS NOT NULL)",
            name="ck_special_clip_entitlement_one_asset",
        ),
        sa.CheckConstraint(
            "credit_price > 0", name="ck_special_clip_entitlement_price"
        ),
        sa.CheckConstraint(
            "spent_paid_credit >= 0 AND spent_free_credit >= 0",
            name="ck_special_clip_entitlement_spent_nonnegative",
        ),
        sa.CheckConstraint(
            "spent_paid_credit + spent_free_credit = credit_price",
            name="ck_special_clip_entitlement_spent_matches_price",
        ),
        sa.ForeignKeyConstraint(
            ["member_id"], ["member.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["character_clip_id"], ["character_clip.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["character_action_id"], ["character_action.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["credit_history_id"], ["credit_history.id"], ondelete="RESTRICT"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("credit_history_id"),
        sa.UniqueConstraint(
            "member_id",
            "idempotency_key",
            name="uq_special_clip_entitlement_member_idempotency",
        ),
    )
    op.create_index(
        "ix_member_special_clip_entitlement_member_id",
        "member_special_clip_entitlement",
        ["member_id"],
    )
    op.create_index(
        "ix_member_special_clip_entitlement_character_clip_id",
        "member_special_clip_entitlement",
        ["character_clip_id"],
    )
    op.create_index(
        "ix_member_special_clip_entitlement_character_action_id",
        "member_special_clip_entitlement",
        ["character_action_id"],
    )
    op.create_index(
        "uq_special_clip_entitlement_clip",
        "member_special_clip_entitlement",
        ["member_id", "character_clip_id"],
        unique=True,
        postgresql_where=sa.text("character_clip_id IS NOT NULL"),
    )
    op.create_index(
        "uq_special_clip_entitlement_action",
        "member_special_clip_entitlement",
        ["member_id", "character_action_id"],
        unique=True,
        postgresql_where=sa.text("character_action_id IS NOT NULL"),
    )

    # 특별행동 시안과 클라이언트가 공통으로 쓰던 초기 가격. 운영자는 app_config 한 행만
    # 바꾸면 앱 배포 없이 조정할 수 있고, 이미 값이 있으면 절대 덮어쓰지 않는다.
    op.execute(
        "INSERT INTO app_config (key, value) VALUES "
        "('price.call_action_cost', '10') ON CONFLICT (key) DO NOTHING"
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(
        sa.text("SELECT 1 FROM member_special_clip_entitlement LIMIT 1")
    ).first():
        raise RuntimeError(
            "refusing special clip entitlement downgrade: purchases exist"
        )
    op.drop_table("member_special_clip_entitlement")
    op.execute(
        "DELETE FROM app_config WHERE key = 'price.call_action_cost' AND value = '10'"
    )
