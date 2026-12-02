import psycopg
import pytest
from tests.migrations.conftest import _upgrade, _downgrade, _rows
from tests.migrations.test_stage_consolidation_migration import seed_old


def test_inbox_upgrade_preserves_rows_and_downgrade_refuses_pending_proof(migration_db):
    _upgrade('061_chat_history_refs')
    seed_old(migration_db)
    _upgrade('075_payment_cancel_audit')
    before = _rows(migration_db, 'SELECT run_id,state,settlement FROM chat_run_finalization')
    _upgrade('076_lifecycle_completion_inbox')
    assert _rows(migration_db, 'SELECT run_id,state,settlement FROM chat_run_finalization') == before
    assert _rows(migration_db, 'SELECT lifecycle_completion_payload,lifecycle_received_at FROM chat_run_finalization') == [
        {'lifecycle_completion_payload': None, 'lifecycle_received_at': None}]
    with psycopg.connect(migration_db) as db:
        db.execute("UPDATE chat_run_finalization SET lifecycle_completion_payload='{}', lifecycle_received_at=now()")
    with pytest.raises(RuntimeError, match='drain completion inbox'):
        _downgrade('075_payment_cancel_audit')
    with psycopg.connect(migration_db) as db:
        db.execute('UPDATE chat_run_finalization SET lifecycle_completion_payload=NULL')
    _downgrade('075_payment_cancel_audit')
    assert _rows(migration_db, 'SELECT run_id,state,settlement FROM chat_run_finalization') == before
