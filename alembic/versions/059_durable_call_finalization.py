"""Durable API-owned run settlement and internal call binding."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "059_durable_call_finalization"
down_revision = "058_file_store_service_prefix"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_run_finalization",
        sa.Column("run_id", sa.String(128), primary_key=True),
        sa.Column(
            "member_id",
            sa.BigInteger(),
            sa.ForeignKey("member.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "character_id",
            sa.BigInteger(),
            sa.ForeignKey("character.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("chapter_uid", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("affinity_base", sa.JSON().with_variant(JSONB, "postgresql")),
        sa.Column("state", sa.String(16), nullable=False, server_default="idle"),
        sa.Column(
            "force_finalize", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "close_without_settlement",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("request_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("claimed_version", sa.Integer()),
        sa.Column("requested_turn_no", sa.Integer()),
        sa.Column("attempt_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "available_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("lease_token", sa.Uuid(as_uuid=True)),
        sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("last_error_code", sa.String(64)),
        sa.Column("settlement", sa.JSON().with_variant(JSONB, "postgresql")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "state IN ('idle','pending','running','succeeded')",
            name="ck_chat_run_finalization_state",
        ),
        sa.CheckConstraint(
            "request_version >= 0 AND attempt_count >= 0 AND (claimed_version IS NULL OR claimed_version >= 0)",
            name="ck_chat_run_finalization_counters",
        ),
        sa.CheckConstraint(
            "state != 'running' OR (lease_token IS NOT NULL AND lease_until IS NOT NULL AND claimed_version IS NOT NULL)",
            name="ck_chat_run_finalization_lease",
        ),
    )
    op.create_index(
        "ix_chat_run_finalization_due",
        "chat_run_finalization",
        ["state", "available_at", "run_id"],
    )
    op.create_index(
        "ix_chat_run_finalization_lease",
        "chat_run_finalization",
        ["state", "lease_until"],
    )
    op.create_index(
        "ix_chat_run_finalization_pair",
        "chat_run_finalization",
        ["member_id", "character_id", "state"],
    )
    op.create_table(
        "call_finalization_intent",
        sa.Column(
            "call_id",
            sa.BigInteger(),
            sa.ForeignKey("video_chatting.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "run_id",
            sa.String(128),
            sa.ForeignKey("chat_run_finalization.run_id"),
            unique=True,
        ),
        sa.Column("end_requested_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "call_end_history_id",
            sa.BigInteger(),
            sa.ForeignKey("chatting_history.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.add_column(
        "chat_stream_turn",
        sa.Column("video_chatting_id", sa.BigInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_chat_stream_turn_video_chatting",
        "chat_stream_turn",
        "video_chatting",
        ["video_chatting_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_chat_stream_turn_video_chatting_id",
        "chat_stream_turn",
        ["video_chatting_id"],
    )


def downgrade():
    op.drop_index(
        "ix_chat_stream_turn_video_chatting_id", table_name="chat_stream_turn"
    )
    op.drop_constraint(
        "fk_chat_stream_turn_video_chatting", "chat_stream_turn", type_="foreignkey"
    )
    op.drop_column("chat_stream_turn", "video_chatting_id")
    op.drop_table("call_finalization_intent")
    op.drop_table("chat_run_finalization")
