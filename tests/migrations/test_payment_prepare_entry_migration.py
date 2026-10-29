import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "155_shorts_media_size_adult"
REVISION = "156_payment_prepare_entry"


def _payment_columns(url: str) -> set[str]:
    return {
        row["column_name"]
        for row in _rows(
            url,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'payment'",
        )
    }


def _payment_indexes(url: str) -> dict[str, str]:
    return {
        row["indexname"]: row["indexdef"]
        for row in _rows(
            url, "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'payment'"
        )
    }


def test_drops_worker_due_time_and_indexes_preparing_expiry(migration_db):
    _upgrade(REVISION)

    assert "prepare_available_at" not in _payment_columns(migration_db)
    indexes = _payment_indexes(migration_db)
    assert "ix_payment_prepare_due" not in indexes
    assert "WHERE" in indexes["ix_payment_preparing_expiry"]
    assert "PREPARING" in indexes["ix_payment_preparing_expiry"]


def test_downgrade_hands_preparing_orders_back_to_the_old_worker(migration_db):
    _upgrade(REVISION)
    with psycopg.connect(migration_db) as db:
        db.execute("INSERT INTO member (id, status) VALUES (1, 'active')")
        db.execute(
            "INSERT INTO credit_package (id, paid_credit, bonus_credit, price) "
            "VALUES (1, 100, 10, 3300)"
        )
        db.execute(
            "INSERT INTO payment (member_id, credit_package_id, order_no, status, amount) "
            "VALUES (1, 1, 'dk_preparing', 'PREPARING', 3300), "
            "(1, 1, 'dk_ready', 'READY', 3300)"
        )
        db.commit()

    _downgrade(BASE)

    assert "ix_payment_prepare_due" in _payment_indexes(migration_db)
    rows = {
        row["order_no"]: row["due"]
        for row in _rows(
            migration_db,
            "SELECT order_no, prepare_available_at IS NOT NULL AS due FROM payment",
        )
    }
    assert rows == {"dk_preparing": True, "dk_ready": False}
