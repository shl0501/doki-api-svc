import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "080_merge_paid_content_heads"
REVISION = "081_payment_outbox"


def test_payment_outbox_upgrade_and_empty_downgrade(migration_db):
    _upgrade(BASE)
    _upgrade(REVISION)

    payment_columns = {
        row["column_name"]
        for row in _rows(
            migration_db,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'payment'",
        )
    }
    assert {
        "idempotency_key",
        "expires_at",
        "prepare_attempt_count",
        "prepare_available_at",
        "prepare_claim_token",
        "prepare_claim_until",
        "prepare_last_error_code",
        "portone_pre_registered_at",
    } <= payment_columns
    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM information_schema.tables "
        "WHERE table_name = 'outbox_event'",
    ) == [{"n": 1}]

    _downgrade(BASE)
    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM information_schema.tables "
        "WHERE table_name = 'outbox_event'",
    ) == [{"n": 0}]


def test_downgrade_refuses_pending_outbox(migration_db):
    _upgrade(REVISION)
    with psycopg.connect(migration_db) as db:
        db.execute(
            "INSERT INTO outbox_event "
            "(event_type, aggregate_type, aggregate_id, deduplication_key, payload) "
            "VALUES ('payment.receipt.email', 'payment', 1, 'payment:1:email', '{}')"
        )
        db.commit()

    try:
        _downgrade(BASE)
    except RuntimeError as exc:
        assert "refusing payment outbox downgrade" in str(exc)
    else:
        raise AssertionError("downgrade must not discard a pending external side effect")
