"""Keep command delivery and completion acknowledgement durable per run."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "066_chat_lifecycle_commands"
down_revision = "065_turn_reconcile_schedule"
branch_labels = None
depends_on = None


def upgrade():
    for column in (
        sa.Column("lifecycle_operation_id", sa.String(128)),
        sa.Column("lifecycle_command_kind", sa.String(32)),
        sa.Column("lifecycle_request", JSONB()),
        sa.Column("lifecycle_dispatched_at", sa.DateTime(timezone=True)),
        sa.Column("lifecycle_result_digest", sa.String(64)),
        sa.Column("lifecycle_applied_at", sa.DateTime(timezone=True)),
        sa.Column("lifecycle_ack_pending_token", sa.Uuid()),
        sa.Column("lifecycle_acknowledged_at", sa.DateTime(timezone=True)),
    ):
        op.add_column("chat_run_finalization", column)
    op.create_unique_constraint(
        "uq_chat_run_finalization_lifecycle_operation_id",
        "chat_run_finalization",
        ["lifecycle_operation_id"],
    )
    op.create_index(
        "ix_lifecycle_delivery_due",
        "chat_run_finalization",
        ["available_at", "run_id"],
        postgresql_where=sa.text(
            "state IN ('pending','running') AND lifecycle_dispatched_at IS NULL"
        ),
    )
    op.create_index(
        "ix_lifecycle_unacknowledged",
        "chat_run_finalization",
        ["run_id"],
        postgresql_where=sa.text(
            "lifecycle_operation_id IS NOT NULL AND lifecycle_acknowledged_at IS NULL"
        ),
    )


def downgrade():
    connection = op.get_bind()
    pending = connection.execute(
        sa.text(
            "SELECT 1 FROM chat_run_finalization WHERE lifecycle_operation_id IS NOT NULL AND lifecycle_acknowledged_at IS NULL LIMIT 1"
        )
    ).first()
    if pending:
        raise RuntimeError("drain and acknowledge lifecycle commands before downgrade")
    op.drop_index("ix_lifecycle_unacknowledged", table_name="chat_run_finalization")
    op.drop_index("ix_lifecycle_delivery_due", table_name="chat_run_finalization")
    op.drop_constraint(
        "uq_chat_run_finalization_lifecycle_operation_id",
        "chat_run_finalization",
        type_="unique",
    )
    for name in (
        "lifecycle_acknowledged_at",
        "lifecycle_ack_pending_token",
        "lifecycle_applied_at",
        "lifecycle_result_digest",
        "lifecycle_dispatched_at",
        "lifecycle_request",
        "lifecycle_command_kind",
        "lifecycle_operation_id",
    ):
        op.drop_column("chat_run_finalization", name)
