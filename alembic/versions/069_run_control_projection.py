"""Store canonical scalar run state and contiguous applied dialogue progress."""
import sqlalchemy as sa
from alembic import op

revision = '069_run_control_projection'
down_revision = '068_committed_turn_marker'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('chat_run_control_projection',
        sa.Column('run_id', sa.String(128), sa.ForeignKey('chat_run_finalization.run_id', ondelete='CASCADE'), primary_key=True),
        sa.Column('state_version', sa.BigInteger(), nullable=False),
        sa.Column('state_digest', sa.String(64), nullable=False),
        sa.Column('admission_closed', sa.Boolean(), nullable=False),
        sa.Column('status', sa.String(16), nullable=False),
        sa.Column('turn_limit', sa.BigInteger()),
        sa.Column('used_turns', sa.BigInteger(), nullable=False),
        sa.Column('assessed_through_turn', sa.BigInteger(), nullable=False),
        sa.Column('cutoff_turn', sa.BigInteger()),
        sa.Column('content_ref', sa.String(128), nullable=False),
        sa.Column('applied_through_turn', sa.BigInteger(), nullable=False, server_default='0'),
        sa.CheckConstraint('state_version >= 0 AND used_turns >= 0 AND assessed_through_turn >= 0 AND applied_through_turn >= 0', name='ck_run_control_counters'),
        sa.CheckConstraint("status IN ('ACTIVE','RESOLVING','COMPLETED','ABANDONED')", name='ck_run_control_status'),
    )
    op.create_index('ix_chat_stream_turn_run_committed', 'chat_stream_turn', ['chat_svc_run_id', 'committed_turn_no'])
    op.create_index('uq_run_event_state_version', 'chat_run_event_receipt', ['run_id', 'state_version'],
        unique=True, postgresql_where=sa.text('job_id IS NULL'), sqlite_where=sa.text('job_id IS NULL'))
    # Earlier READY receipts already proved exact turn identity; no inference
    # from local history order or timestamps is permitted for legacy rows.
    op.execute(sa.text("""UPDATE chat_stream_turn AS t SET committed_turn_no = r.turn_no
        FROM chat_run_event_receipt AS r
        WHERE t.committed_turn_no IS NULL AND t.status = 'completed'
        AND r.state = 'applied' AND r.turn_no >= 0
        AND t.chat_svc_run_id = r.run_id AND t.generation_job_id = r.job_id
        AND t.generation_attempt = r.attempt AND CAST(t.terminal_event_id AS TEXT) = r.terminal_event_id"""))


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM chat_run_control_projection LIMIT 1')).first():
        raise RuntimeError('retain canonical run state and completion fences; downgrade requires an unused projection')
    op.drop_index('uq_run_event_state_version', table_name='chat_run_event_receipt')
    op.drop_index('ix_chat_stream_turn_run_committed', table_name='chat_stream_turn')
    op.drop_table('chat_run_control_projection')
