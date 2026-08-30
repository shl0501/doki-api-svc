"""Track the current chat-svc generation attempt in the public turn ledger."""

import sqlalchemy as sa
from alembic import op


revision = "036_chat_stream_attempt"
down_revision = "035_character_handle_slug"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chat_stream_turn",
        sa.Column(
            "generation_attempt",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "chat_stream_turn",
        sa.Column("execution_mode", sa.String(length=16), nullable=True),
    )
    op.add_column(
        "chat_stream_turn",
        sa.Column("failure_code", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "chat_stream_turn",
        sa.Column("failure_retryable", sa.Boolean(), nullable=True),
    )
    op.create_check_constraint(
        "ck_chat_stream_turn_generation_attempt",
        "chat_stream_turn",
        "generation_attempt >= 0",
    )
    op.create_check_constraint(
        "ck_chat_stream_turn_execution_mode",
        "chat_stream_turn",
        "execution_mode IS NULL OR execution_mode IN ('worker','inline')",
    )
    op.create_check_constraint(
        "ck_chat_stream_turn_failure_pair",
        "chat_stream_turn",
        "(failure_code IS NULL AND failure_retryable IS NULL) OR "
        "(failure_code IS NOT NULL AND failure_retryable IS NOT NULL)",
    )
    op.create_index(
        "ix_chat_stream_turn_unfinished_mode",
        "chat_stream_turn",
        ["execution_mode", "status", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_chat_stream_turn_unfinished_mode", table_name="chat_stream_turn"
    )
    op.drop_constraint(
        "ck_chat_stream_turn_failure_pair", "chat_stream_turn", type_="check"
    )
    op.drop_constraint(
        "ck_chat_stream_turn_execution_mode", "chat_stream_turn", type_="check"
    )
    op.drop_constraint(
        "ck_chat_stream_turn_generation_attempt", "chat_stream_turn", type_="check"
    )
    op.drop_column("chat_stream_turn", "failure_retryable")
    op.drop_column("chat_stream_turn", "failure_code")
    op.drop_column("chat_stream_turn", "execution_mode")
    op.drop_column("chat_stream_turn", "generation_attempt")
