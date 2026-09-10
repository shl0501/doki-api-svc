"""Separate lifetime claims from consecutive finalization failures."""

import sqlalchemy as sa

from alembic import op

revision = "063_finalization_retry_state"
down_revision = "062_stage_consolidation"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "chat_run_finalization",
        sa.Column("failure_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.drop_constraint(
        "ck_chat_run_finalization_counters", "chat_run_finalization", type_="check"
    )
    op.create_check_constraint(
        "ck_chat_run_finalization_counters",
        "chat_run_finalization",
        "request_version >= 0 AND attempt_count >= 0 AND failure_count >= 0 AND (claimed_version IS NULL OR claimed_version >= 0)",
    )


def downgrade():
    op.drop_constraint(
        "ck_chat_run_finalization_counters", "chat_run_finalization", type_="check"
    )
    op.create_check_constraint(
        "ck_chat_run_finalization_counters",
        "chat_run_finalization",
        "request_version >= 0 AND attempt_count >= 0 AND (claimed_version IS NULL OR claimed_version >= 0)",
    )
    op.drop_column("chat_run_finalization", "failure_count")
