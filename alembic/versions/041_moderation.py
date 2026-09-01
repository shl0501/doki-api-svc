"""character_block, content_report — 차단과 신고. App Store 1.2 대응."""

import sqlalchemy as sa
from alembic import op

revision = "041_moderation"
down_revision = "040_character_uid_runtime"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "character_block",
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column("member_id", sa.BigInteger(), sa.ForeignKey("member.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("character_id", sa.BigInteger(), sa.ForeignKey("character.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("member_id", "character_id", name="uq_character_block_member_character"),
    )
    op.create_table(
        "content_report",
        sa.Column("id", sa.BigInteger(), autoincrement=True, primary_key=True),
        sa.Column("member_id", sa.BigInteger(), sa.ForeignKey("member.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("target_type", sa.String(20), nullable=False),
        sa.Column("target_id", sa.BigInteger(), nullable=False),
        sa.Column("snapshot", sa.Text(), nullable=True),
        sa.Column("reason", sa.String(20), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("content_report")
    op.drop_table("character_block")
