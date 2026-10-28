"""Record the last notification permission reported by each app installation.

Revision ID: 153_notification_permission
Revises: 152_feedback_ask_limit
Create Date: 2026-10-28
"""

import sqlalchemy as sa
from alembic import op


revision = "153_notification_permission"
down_revision = "152_feedback_ask_limit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "member_notification_permission",
        sa.Column("installation_id", sa.String(36), primary_key=True),
        sa.Column("member_id", sa.BigInteger(), sa.ForeignKey("member.id", ondelete="CASCADE"), nullable=False),
        sa.Column("platform", sa.String(10), nullable=False),
        sa.Column("permission_status", sa.String(20), nullable=False),
        sa.Column("first_reported_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("last_reported_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_member_notification_permission_member_id", "member_notification_permission", ["member_id"])
    op.create_index("ix_member_notification_permission_last_reported_at", "member_notification_permission", ["last_reported_at"])


def downgrade() -> None:
    op.drop_index("ix_member_notification_permission_last_reported_at", table_name="member_notification_permission")
    op.drop_index("ix_member_notification_permission_member_id", table_name="member_notification_permission")
    op.drop_table("member_notification_permission")
