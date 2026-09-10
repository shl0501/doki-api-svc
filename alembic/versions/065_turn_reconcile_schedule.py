"""Persist fair, fenced due-time scheduling for unfinished Chat references."""

import sqlalchemy as sa
from alembic import op

revision = "065_turn_reconcile_schedule"
down_revision = "064_call_session_intent"
branch_labels = None
depends_on = None


def upgrade():
    for column in (
        sa.Column(
            "reconcile_available_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("reconcile_claim_token", sa.Uuid()),
        sa.Column("reconcile_lease_until", sa.DateTime(timezone=True)),
        sa.Column(
            "reconcile_miss_count", sa.Integer(), nullable=False, server_default="0"
        ),
    ):
        op.add_column("chat_stream_turn", column)
    op.create_check_constraint(
        "ck_chat_stream_turn_reconcile_misses",
        "chat_stream_turn",
        "reconcile_miss_count >= 0",
    )
    op.create_check_constraint(
        "ck_chat_stream_turn_reconcile_lease",
        "chat_stream_turn",
        "(reconcile_claim_token IS NULL) = (reconcile_lease_until IS NULL)",
    )
    op.create_index(
        "ix_chat_stream_turn_pair_unfinished",
        "chat_stream_turn",
        ["member_id", "character_id"],
        postgresql_where=sa.text("status IN ('pending','streaming')"),
    )
    op.create_index(
        "ix_chat_stream_turn_pair_due",
        "chat_stream_turn",
        ["member_id", "character_id", "status", "reconcile_available_at", "id"],
    )
    op.create_index(
        "ix_chat_stream_turn_run_due",
        "chat_stream_turn",
        ["chat_svc_run_id", "status", "reconcile_available_at", "id"],
    )


def downgrade():
    raise RuntimeError(
        "Drain reconciliation claims and deploy compatible readers; do not discard recovery state"
    )
