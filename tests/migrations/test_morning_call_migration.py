import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade

BASE = "100_preregister_offer"
REVISION = "101_morning_call"


def test_upgrade_and_empty_downgrade(migration_db):
    _upgrade(REVISION)
    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM information_schema.tables WHERE table_name IN ('morning_call_schedule','morning_call_occurrence')",
    ) == [{"n": 2}]
    indexes = {
        row["indexname"]
        for row in _rows(
            migration_db,
            "SELECT indexname FROM pg_indexes WHERE tablename IN ('morning_call_schedule','morning_call_occurrence','outbox_event')",
        )
    }
    assert {
        "ix_morning_call_due",
        "uq_morning_call_occurrence",
        "ix_outbox_event_type_due",
        "ix_outbox_event_type_lease",
    } <= indexes
    _downgrade(BASE)
    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM information_schema.tables WHERE table_name = 'morning_call_schedule'",
    ) == [{"n": 0}]


def test_downgrade_preserves_queued_work(migration_db):
    _upgrade(REVISION)
    with psycopg.connect(migration_db) as db:
        db.execute(
            "INSERT INTO outbox_event (event_type, aggregate_type, aggregate_id, deduplication_key, payload) VALUES ('morning_call.push','morning_call',1,'morning-call-test','{}')"
        )
        db.commit()
    with pytest.raises(RuntimeError, match="refusing morning call downgrade"):
        _downgrade(BASE)
