"""Persist per-member chat room pin, notification, and hide preferences."""

from alembic import op
import sqlalchemy as sa

revision = "130_chat_room_preferences"
down_revision = "126_register_han_jiwoo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chatting_room", sa.Column("is_pinned", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("chatting_room", sa.Column("notifications_muted", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column("chatting_room", sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("chatting_room", "hidden_at")
    op.drop_column("chatting_room", "notifications_muted")
    op.drop_column("chatting_room", "is_pinned")
