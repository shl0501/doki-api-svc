from pathlib import Path
from runpy import run_path

import psycopg
import pytest
from sqlalchemy import create_engine, inspect

from app.config import get_settings
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from tests.migrations.conftest import _rows, _upgrade
from tests.migrations.test_stage_consolidation_migration import seed_old


def test_reconcile_migration_has_expected_parent_and_refuses_destructive_downgrade():
    migration = run_path(
        str(
            Path(__file__).parents[2]
            / "alembic/versions/065_turn_reconcile_schedule.py"
        )
    )
    assert migration["revision"] == "065_turn_reconcile_schedule"
    assert migration["down_revision"] == "064_call_session_intent"
    with pytest.raises(RuntimeError, match="recovery state"):
        migration["downgrade"]()


def test_existing_pending_rows_become_due_without_inventing_terminal_state(
    migration_db,
):
    _upgrade("061_chat_history_refs")
    seed_old(migration_db)
    _upgrade("064_call_session_intent")
    with psycopg.connect(migration_db) as db:
        db.execute(
            "INSERT INTO chatting_room(id,member_id,character_id,member_character_id) VALUES(1,1,1,1)"
        )
        db.execute(
            "INSERT INTO chat_stream_turn(id,member_id,character_id,chatting_room_id,client_message_id,user_message,chat_svc_run_id) VALUES('legacy',1,1,1,'legacy','pending','run')"
        )
    _upgrade("head")
    row = _rows(
        migration_db,
        "SELECT status, generation_attempt, reconcile_miss_count, reconcile_claim_token, reconcile_lease_until, reconcile_available_at <= clock_timestamp() AS due FROM chat_stream_turn",
    )[0]
    assert row == dict(
        status="pending",
        generation_attempt=0,
        reconcile_miss_count=0,
        reconcile_claim_token=None,
        reconcile_lease_until=None,
        due=True,
    )
    for assignment in (
        "reconcile_miss_count=-1",
        "reconcile_claim_token=gen_random_uuid()",
        "reconcile_lease_until=now()",
    ):
        with psycopg.connect(migration_db) as db:
            with pytest.raises(psycopg.errors.CheckViolation):
                db.execute("UPDATE chat_stream_turn SET " + assignment)
    engine = create_engine(get_settings().database_url_sync)
    try:
        actual = inspect(engine)
        assert {c["name"] for c in actual.get_columns("chat_stream_turn")} == set(
            ChatStreamTurn.__table__.c.keys()
        )
        assert {
            i["name"]
            for i in actual.get_indexes("chat_stream_turn")
            if not i.get("duplicates_constraint")
        } == {i.name for i in ChatStreamTurn.__table__.indexes}
    finally:
        engine.dispose()
