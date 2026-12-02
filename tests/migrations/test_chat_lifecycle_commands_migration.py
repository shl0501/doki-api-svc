import psycopg
import pytest
from tests.migrations.conftest import _rows, _upgrade, _downgrade
from tests.migrations.test_stage_consolidation_migration import seed_old


def test_upgrade_preserves_old_intents_and_downgrade_requires_acknowledged_drain(
    migration_db,
):
    _upgrade("061_chat_history_refs")
    seed_old(migration_db)
    _upgrade("069_shorts_sort_order")
    before = _rows(
        migration_db,
        "SELECT run_id,state,settlement FROM chat_run_finalization ORDER BY run_id",
    )
    _upgrade("070_chat_lifecycle_commands")
    assert (
        _rows(
            migration_db,
            "SELECT run_id,state,settlement FROM chat_run_finalization ORDER BY run_id",
        )
        == before
    )
    with psycopg.connect(migration_db) as db:
        db.execute(
            "UPDATE chat_run_finalization SET lifecycle_operation_id='operation', lifecycle_command_kind='FINALIZE' WHERE run_id=(SELECT run_id FROM chat_run_finalization LIMIT 1)"
        )
    assert _rows(
        migration_db,
        "SELECT 1 FROM chat_run_finalization WHERE lifecycle_operation_id='operation'",
    )
    with pytest.raises(RuntimeError, match="drain and acknowledge"):
        _downgrade("069_shorts_sort_order")
    with psycopg.connect(migration_db) as db:
        db.execute(
            "UPDATE chat_run_finalization SET lifecycle_acknowledged_at=now() WHERE lifecycle_operation_id='operation'"
        )
    _downgrade("069_shorts_sort_order")
    assert (
        _rows(
            migration_db,
            "SELECT run_id,state,settlement FROM chat_run_finalization ORDER BY run_id",
        )
        == before
    )
