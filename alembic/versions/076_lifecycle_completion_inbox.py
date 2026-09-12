"""Retain received completion proof across local waits and process restarts."""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from alembic import op

revision = '076_lifecycle_completion_inbox'
down_revision = '075_payment_cancel_audit'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('chat_run_finalization', sa.Column('lifecycle_completion_payload', postgresql.JSONB(), nullable=True))
    op.add_column('chat_run_finalization', sa.Column('lifecycle_received_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('ix_lifecycle_completion_inbox', 'chat_run_finalization', ['state', 'available_at', 'run_id'],
        postgresql_where=sa.text('lifecycle_completion_payload IS NOT NULL'))


def downgrade():
    if op.get_bind().scalar(sa.text('SELECT 1 FROM chat_run_finalization WHERE lifecycle_completion_payload IS NOT NULL LIMIT 1')):
        raise RuntimeError('drain completion inbox before downgrade')
    op.drop_index('ix_lifecycle_completion_inbox', table_name='chat_run_finalization')
    op.drop_column('chat_run_finalization', 'lifecycle_received_at')
    op.drop_column('chat_run_finalization', 'lifecycle_completion_payload')
