import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "196_android_only_content_access"
REVISION = "197_run_event_ack_ended"

INSERT = (
    "INSERT INTO chat_run_event_receipt "
    "(event_id, run_id, state_version, digest, schema_version, state, ack_pending) "
    "VALUES (%s, 'run-1', %s, 'd', 1, %s, true)"
)


def _insert(url, event_id, version, state):
    with psycopg.connect(url) as db:
        db.execute(INSERT, (event_id, version, state))
        db.commit()


def test_a_quarantined_receipt_can_wait_for_its_ack_only_after_the_upgrade(migration_db):
    _upgrade(BASE)
    with pytest.raises(psycopg.errors.CheckViolation):
        _insert(migration_db, "e-1", 1, "quarantined")

    _upgrade(REVISION)
    _insert(migration_db, "e-1", 1, "quarantined")
    _insert(migration_db, "e-2", 2, "applied")
    with pytest.raises(psycopg.errors.CheckViolation):
        _insert(migration_db, "e-3", 3, "deferred")


def test_downgrade_drops_the_pending_mark_of_quarantined_receipts(migration_db):
    _upgrade(REVISION)
    _insert(migration_db, "e-1", 1, "quarantined")
    _insert(migration_db, "e-2", 2, "applied")

    _downgrade(BASE)

    rows = _rows(migration_db, "SELECT event_id, state, ack_pending FROM chat_run_event_receipt ORDER BY 1")
    assert [(row["event_id"], row["state"], row["ack_pending"]) for row in rows] == [
        ("e-1", "quarantined", False),
        ("e-2", "applied", True),
    ]
    with pytest.raises(psycopg.errors.CheckViolation):
        _insert(migration_db, "e-3", 3, "quarantined")
