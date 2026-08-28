"""durable chat stream turn ledger."""

import sqlalchemy as sa
from alembic import op


revision = "033_chat_stream_turn"
down_revision = "032_chat_character_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "chat_stream_turn",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("character_id", sa.BigInteger(), nullable=False),
        sa.Column("chatting_room_id", sa.BigInteger(), nullable=False),
        sa.Column("client_message_id", sa.String(length=128), nullable=False),
        sa.Column("user_message", sa.Text(), nullable=False),
        sa.Column("chat_svc_run_id", sa.String(length=128), nullable=True),
        sa.Column("generation_job_id", sa.String(length=128), nullable=True),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("last_event_id", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("terminal_event_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.ForeignKeyConstraint(["member_id"], ["member.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["character_id"], ["character.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["chatting_room_id"], ["chatting_room.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "member_id", "client_message_id", name="uq_chat_stream_turn_member_client_message"
        ),
        sa.CheckConstraint(
            "status IN ('pending','streaming','completed','failed')",
            name="ck_chat_stream_turn_status",
        ),
    )
    op.create_index("ix_chat_stream_turn_status", "chat_stream_turn", ["status"])
    op.create_index(
        "ix_chat_stream_turn_member_character_created",
        "chat_stream_turn",
        ["member_id", "character_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_chat_stream_turn_member_character_created", table_name="chat_stream_turn")
    op.drop_index("ix_chat_stream_turn_status", table_name="chat_stream_turn")
    op.drop_table("chat_stream_turn")
