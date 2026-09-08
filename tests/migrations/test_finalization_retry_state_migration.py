import psycopg
import pytest

from tests.migrations.conftest import _rows, _upgrade
from tests.migrations.test_stage_consolidation_migration import seed_old


def test_retry_counter_expands_existing_rows_and_rejects_negative(migration_db):
    _upgrade("061_chat_history_refs")
    seed_old(migration_db)
    _upgrade("063_finalization_retry_state")
    assert _rows(migration_db, "SELECT failure_count FROM chat_run_finalization") == [
        {"failure_count": 0}
    ]
    with psycopg.connect(migration_db) as db:
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute("UPDATE chat_run_finalization SET failure_count=-1")
