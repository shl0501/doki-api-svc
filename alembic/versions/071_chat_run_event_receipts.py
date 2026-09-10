"""Persist canonical generation receipt application and ACK intent atomically."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = '071_chat_run_event_receipts'
down_revision = '070_chat_lifecycle_commands'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('chat_run_event_receipt',
        sa.Column('event_id', sa.String(128), primary_key=True),
        sa.Column('run_id', sa.String(128), nullable=False),
        sa.Column('job_id', sa.String(128)),
        sa.Column('attempt', sa.BigInteger()),
        sa.Column('terminal_event_id', sa.String(128)),
        sa.Column('state_version', sa.BigInteger(), nullable=False),
        sa.Column('turn_no', sa.BigInteger()),
        sa.Column('digest', sa.String(64), nullable=False),
        sa.Column('schema_version', sa.BigInteger(), nullable=False),
        sa.Column('state', sa.String(16), nullable=False),
        sa.Column('payload', JSONB()),
        sa.Column('applied_at', sa.DateTime(timezone=True)),
        sa.Column('ack_pending', sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column('claim_token', sa.String(128)),
        sa.Column('claim_until', sa.DateTime(timezone=True)),
        sa.Column('next_due', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column('error_code', sa.String(64)),
        sa.UniqueConstraint('job_id', 'attempt', 'terminal_event_id', name='uq_run_event_generation'),
        sa.CheckConstraint("state IN ('deferred','applied','quarantined')", name='ck_run_event_state'),
        sa.CheckConstraint("NOT ack_pending OR state = 'applied'", name='ck_run_event_ack_applied'),
        sa.CheckConstraint('(claim_token IS NULL) = (claim_until IS NULL)', name='ck_run_event_claim_pair'),
    )
    op.create_index('ix_run_event_ack_due', 'chat_run_event_receipt', ['ack_pending', 'next_due'])
    op.create_index('ix_run_event_apply_due', 'chat_run_event_receipt', ['state', 'next_due'])
    op.create_index('ix_run_event_run_turn', 'chat_run_event_receipt', ['run_id', 'turn_no'])


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM chat_run_event_receipt LIMIT 1')).first():
        raise RuntimeError('retain run event receipt identities; downgrade requires an unused table')
    op.drop_table('chat_run_event_receipt')
