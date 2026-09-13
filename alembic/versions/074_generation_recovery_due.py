"""Bounded indexed generation recovery and explicit quarantine metadata."""
import sqlalchemy as sa
from alembic import op

revision = '074_generation_recovery_due'
down_revision = '073_run_control_projection'
branch_labels = None
depends_on = None


def _bounds():
    if op.get_bind().dialect.name == 'postgresql':
        op.execute("SET LOCAL lock_timeout = '500ms'")
        op.execute("SET LOCAL statement_timeout = '10s'")


def upgrade():
    _bounds()
    op.add_column('chat_stream_turn', sa.Column('recovery_owner_version', sa.Integer()))
    op.create_check_constraint('ck_chat_turn_recovery_owner', 'chat_stream_turn', 'recovery_owner_version IS NULL OR recovery_owner_version = 1')
    op.add_column('chat_stream_turn', sa.Column('reconcile_error_code', sa.String(64)))
    op.add_column('chat_stream_turn', sa.Column('reconcile_quarantined_at', sa.DateTime(timezone=True)))
    predicate = sa.text("reconcile_quarantined_at IS NULL AND status IN ('pending','streaming') AND chat_svc_run_id IS NOT NULL")
    op.create_index('ix_chat_stream_turn_recovery_due', 'chat_stream_turn', ['reconcile_available_at', 'id'],
                    postgresql_where=predicate, sqlite_where=predicate)
    predicate = sa.text("reconcile_quarantined_at IS NULL AND status = 'completed' AND committed_turn_no IS NULL")
    op.create_index('ix_chat_stream_turn_marker_due', 'chat_stream_turn', ['reconcile_available_at', 'id'],
                    postgresql_where=predicate, sqlite_where=predicate)

    predicate = sa.text("recovery_owner_version = 1 AND reconcile_quarantined_at IS NULL AND (status IN ('pending','streaming') OR (status = 'completed' AND committed_turn_no IS NULL))")
    op.create_index('ix_chat_stream_turn_owned_due', 'chat_stream_turn', ['reconcile_available_at', 'id'],
                    postgresql_where=predicate, sqlite_where=predicate)


def downgrade():
    _bounds()
    if op.get_bind().execute(sa.text("SELECT 1 FROM chat_stream_turn WHERE (recovery_owner_version = 1 AND (status IN ('pending','streaming') OR (status = 'completed' AND committed_turn_no IS NULL))) OR reconcile_quarantined_at IS NOT NULL LIMIT 1")).first():
        raise RuntimeError('retain generation recovery quarantines before downgrade')
    op.drop_index('ix_chat_stream_turn_owned_due', table_name='chat_stream_turn')
    op.drop_index('ix_chat_stream_turn_marker_due', table_name='chat_stream_turn')
    op.drop_index('ix_chat_stream_turn_recovery_due', table_name='chat_stream_turn')
    op.drop_column('chat_stream_turn', 'reconcile_quarantined_at')
    op.drop_column('chat_stream_turn', 'reconcile_error_code')

    op.drop_constraint('ck_chat_turn_recovery_owner', 'chat_stream_turn', type_='check')
    op.drop_column('chat_stream_turn', 'recovery_owner_version')
