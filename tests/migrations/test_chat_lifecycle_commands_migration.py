import psycopg
import pytest
from sqlalchemy import create_engine, inspect

from app.config import get_settings
from app.models.chatting.chat_run_finalization import ChatRunFinalization
from tests.migrations.conftest import _rows, _upgrade, _downgrade
from tests.migrations.test_stage_consolidation_migration import seed_old


def test_upgrade_preserves_old_intents_and_downgrade_requires_acknowledged_drain(
    migration_db,
):
    _upgrade("061_chat_history_refs")
    seed_old(migration_db)
    _upgrade("065_turn_reconcile_schedule")
    before = _rows(
        migration_db,
        "SELECT run_id,state,settlement FROM chat_run_finalization ORDER BY run_id",
    )
    _upgrade("head")
    assert (
        _rows(
            migration_db,
            "SELECT run_id,state,settlement FROM chat_run_finalization ORDER BY run_id",
        )
        == before
    )
    engine = create_engine(get_settings().database_url_sync)
    try:
        actual = inspect(engine)
        assert {c["name"] for c in actual.get_columns("chat_run_finalization")} == set(
            ChatRunFinalization.__table__.c.keys()
        )
        assert {
            i["name"]
            for i in actual.get_indexes("chat_run_finalization")
            if not i.get("duplicates_constraint")
        } == {i.name for i in ChatRunFinalization.__table__.indexes}
    finally:
        engine.dispose()
    with psycopg.connect(migration_db) as db:
        db.execute(
            "UPDATE chat_run_finalization SET lifecycle_operation_id='operation', lifecycle_command_kind='FINALIZE' WHERE run_id=(SELECT run_id FROM chat_run_finalization LIMIT 1)"
        )
    assert _rows(
        migration_db,
        "SELECT 1 FROM chat_run_finalization WHERE lifecycle_operation_id='operation'",
    )
    with pytest.raises(RuntimeError, match="drain and acknowledge"):
        _downgrade("065_turn_reconcile_schedule")
    with psycopg.connect(migration_db) as db:
        db.execute(
            "UPDATE chat_run_finalization SET lifecycle_acknowledged_at=now() WHERE lifecycle_operation_id='operation'"
        )
    _downgrade("065_turn_reconcile_schedule")
    assert (
        _rows(
            migration_db,
            "SELECT run_id,state,settlement FROM chat_run_finalization ORDER BY run_id",
        )
        == before
    )
