"""Store streamed dialogue as Chat-owned references.

Revision ID: 060_chat_history_refs
Revises: 059_durable_call_finalization
"""

import sqlalchemy as sa

from alembic import op

revision = "060_chat_history_refs"
down_revision = "059_durable_call_finalization"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chat_stream_turn",
        sa.Column("user_message_fingerprint", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "chatting_history",
        sa.Column("chat_stream_turn_id", sa.String(length=36), nullable=True),
    )
    op.add_column(
        "chatting_history",
        sa.Column("chat_segment_index", sa.SmallInteger(), nullable=True),
    )
    op.create_foreign_key(
        "fk_chatting_history_stream_turn",
        "chatting_history",
        "chat_stream_turn",
        ["chat_stream_turn_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint(
        "uq_chatting_history_stream_turn_segment",
        "chatting_history",
        ["chat_stream_turn_id", "chat_segment_index"],
    )
    op.create_check_constraint(
        "ck_chatting_history_stream_reference",
        "chatting_history",
        "(chat_stream_turn_id IS NULL AND chat_segment_index IS NULL) OR "
        "(chat_stream_turn_id IS NOT NULL AND chat_segment_index IS NOT NULL "
        "AND content IS NULL AND sender_type IS NOT NULL "
        "AND message_type IS NOT NULL AND "
        "message_type = 'text' AND "
        "((chat_segment_index = -1 AND sender_type = 'user') OR "
        "(chat_segment_index >= 0 AND sender_type = 'character')))",
    )


def downgrade() -> None:
    reference_exists = op.get_bind().execute(
        sa.text(
            "SELECT 1 WHERE "
            "EXISTS (SELECT 1 FROM chatting_history "
            "WHERE chat_stream_turn_id IS NOT NULL) OR "
            "EXISTS (SELECT 1 FROM chat_stream_turn "
            "WHERE user_message_fingerprint IS NOT NULL)"
        )
    ).scalar()
    if reference_exists is not None:
        raise RuntimeError(
            "cannot downgrade 060_chat_history_refs while Chat-owned history "
            "references or fingerprint-only turns exist; export or restore "
            "dialogue bodies first"
        )
    op.drop_constraint(
        "ck_chatting_history_stream_reference", "chatting_history", type_="check"
    )
    op.drop_constraint(
        "uq_chatting_history_stream_turn_segment", "chatting_history", type_="unique"
    )
    op.drop_constraint(
        "fk_chatting_history_stream_turn", "chatting_history", type_="foreignkey"
    )
    op.drop_column("chatting_history", "chat_segment_index")
    op.drop_column("chatting_history", "chat_stream_turn_id")
    op.drop_column("chat_stream_turn", "user_message_fingerprint")
