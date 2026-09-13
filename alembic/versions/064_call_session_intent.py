"""Persist fixed call session requests, recoverable claims and end intent reason."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "064_call_session_intent"
down_revision = "063_finalization_retry_state"
branch_labels = None
depends_on = None

CHECKS = {
    "ck_call_session_counters": "session_attempt_count >= 0 AND session_failure_count >= 0",
    "ck_call_session_request": "(session_idempotency_key IS NULL) = (session_request IS NULL)",
    "ck_call_session_requested": "session_requested_at IS NULL OR session_request IS NOT NULL",
    "ck_call_session_lease": "(session_claim_token IS NULL) = (session_claim_until IS NULL)",
    "ck_call_session_claim_request": "session_claim_token IS NULL OR session_requested_at IS NOT NULL",
    "ck_call_end_reason": "end_reason IS NULL OR end_reason IN ('USER_END','ABANDONED_REENTRY')",
}
COLUMNS = [
    sa.Column("session_idempotency_key", sa.String(64)),
    sa.Column("session_request", JSONB()),
    sa.Column("session_requested_at", sa.DateTime(timezone=True)),
    sa.Column(
        "session_available_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.Column("session_claim_token", sa.Uuid()),
    sa.Column("session_claim_until", sa.DateTime(timezone=True)),
    sa.Column(
        "session_attempt_count", sa.Integer(), server_default="0", nullable=False
    ),
    sa.Column(
        "session_failure_count", sa.Integer(), server_default="0", nullable=False
    ),
    sa.Column("session_last_error_code", sa.String(64)),
    sa.Column("end_reason", sa.String(32)),
]


def upgrade():
    for column in COLUMNS:
        op.add_column("call_finalization_intent", column)
    op.create_unique_constraint(
        "uq_call_session_idempotency_key",
        "call_finalization_intent",
        ["session_idempotency_key"],
    )
    for name, condition in CHECKS.items():
        op.create_check_constraint(name, "call_finalization_intent", condition)
    op.create_index(
        "ix_call_session_due",
        "call_finalization_intent",
        ["session_available_at", "call_id"],
    )
    # Old writers only persisted end_requested_at for explicit finite end.
    op.execute(
        "UPDATE call_finalization_intent SET end_reason='USER_END' WHERE end_requested_at IS NOT NULL"
    )


def downgrade():
    raise RuntimeError(
        "Durable session intents require a compatible reader and drain; do not discard recovery state"
    )
