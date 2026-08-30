"""Persist message vs opening stream operations on the public turn ledger."""

import sqlalchemy as sa
from alembic import op

revision = "037_chat_stream_operation"
down_revision = "036_chat_stream_attempt"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chat_stream_turn",
        sa.Column(
            "operation_kind",
            sa.String(16),
            nullable=False,
            server_default="message",
        ),
    )
    op.create_check_constraint(
        "ck_chat_stream_turn_operation_kind",
        "chat_stream_turn",
        "operation_kind IN ('message','opening')",
    )
    op.create_index(
        "ix_chat_stream_turn_run_operation_status",
        "chat_stream_turn",
        ["chat_svc_run_id", "operation_kind", "status"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_chat_stream_turn_run_operation_status",
        table_name="chat_stream_turn",
    )
    op.drop_constraint(
        "ck_chat_stream_turn_operation_kind", "chat_stream_turn", type_="check"
    )
    op.drop_column("chat_stream_turn", "operation_kind")
