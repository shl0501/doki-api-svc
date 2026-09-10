import psycopg
import pytest

from tests.migrations.conftest import _rows, _upgrade
from tests.migrations.test_stage_consolidation_migration import seed_old


def test_session_expansion_preserves_old_writer_and_enforces_pairs(migration_db):
    _upgrade("061_chat_history_refs")
    seed_old(migration_db)
    _upgrade("064_call_session_intent")
    row = _rows(
        migration_db,
        "SELECT session_idempotency_key, session_request, session_attempt_count, end_reason FROM call_finalization_intent",
    )[0]
    assert row == {
        "session_idempotency_key": None,
        "session_request": None,
        "session_attempt_count": 0,
        "end_reason": None,
    }
    for assignment in [
        "session_failure_count=-1",
        "session_claim_token=gen_random_uuid()",
        "session_requested_at=now()",
        "session_idempotency_key='orphan'",
    ]:
        with psycopg.connect(migration_db) as db:
            with pytest.raises(psycopg.errors.CheckViolation):
                db.execute("UPDATE call_finalization_intent SET " + assignment)
    with psycopg.connect(migration_db) as db:
        db.execute("INSERT INTO call_finalization_intent (call_id) VALUES (2)")
    assert len(_rows(migration_db, "SELECT * FROM call_finalization_intent")) == 2
