"""Preserve consumed dialogue identity after failed terminal receipt compaction."""
import sqlalchemy as sa
from alembic import op

revision = '068_committed_turn_marker'
down_revision = '067_chat_run_event_receipts'
branch_labels = None
depends_on = None


def upgrade():
    op.add_column('chat_stream_turn', sa.Column('committed_turn_no', sa.BigInteger()))


def downgrade():
    if op.get_bind().execute(sa.text('SELECT 1 FROM chat_stream_turn WHERE committed_turn_no IS NOT NULL LIMIT 1')).first():
        raise RuntimeError('retain committed dialogue retry fences; downgrade requires unused markers')
    op.drop_column('chat_stream_turn', 'committed_turn_no')
