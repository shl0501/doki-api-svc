"""Add logical occurrence time to chatting history."""

import sqlalchemy as sa
from alembic import op

revision = "052_chatting_history_occurred_at"
down_revision = "051_notice_config"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chatting_history",
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(
        "UPDATE chatting_history SET occurred_at = created_at "
        "WHERE occurred_at IS NULL"
    )
    op.create_index(
        "ix_chatting_history_room_occurred_id",
        "chatting_history",
        ["chatting_room_id", "occurred_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_chatting_history_room_occurred_id",
        table_name="chatting_history",
    )
    op.drop_column("chatting_history", "occurred_at")
