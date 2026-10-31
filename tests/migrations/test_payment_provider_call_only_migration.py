import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "161_payment_provider_call"
REVISION = "162_payment_provider_call_only"

OLD_COLUMNS = {
    "prepare_attempt_count",
    "prepare_claim_token",
    "prepare_claim_until",
    "prepare_last_error_code",
}


def _payment_columns(url: str) -> set[str]:
    return {
        row["column_name"]
        for row in _rows(
            url,
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'payment'",
        )
    }


def _seed(url: str) -> None:
    with psycopg.connect(url) as db:
        db.execute("INSERT INTO party (id) VALUES (1)")
        db.execute(
            "INSERT INTO credit_package (id, paid_credit, bonus_credit, price) "
            "VALUES (1, 100, 10, 3300)"
        )
        db.commit()


def test_takes_rows_written_only_to_the_old_columns_then_drops_them(migration_db):
    _upgrade(BASE)
    _seed(migration_db)
    with psycopg.connect(migration_db) as db:
        # 161 배포 중 160 이하 이미지가 옛 칸에만 쓴 행과, 161 이미지가 두 칸에 쓴 행.
        db.execute(
            "INSERT INTO payment (party_id, credit_package_id, order_no, status, amount, "
            "prepare_attempt_count, prepare_claim_token, prepare_claim_until, "
            "prepare_last_error_code) VALUES "
            "(1, 1, 'dk_old_only', 'APPROVING', 3300, 2, "
            "'6f1c1c52-8a6e-4c55-9d0b-5f3f3c1d2e4a', '2026-10-31T01:00:00Z', 'TRANSPORT')"
        )
        db.execute(
            "INSERT INTO payment (party_id, credit_package_id, order_no, status, amount, "
            "prepare_attempt_count, provider_call_attempts, "
            "prepare_last_error_code, provider_call_last_error) VALUES "
            "(1, 1, 'dk_both', 'FAILED', 3300, 1, 1, 'INVALID_REQUEST', 'INVALID_REQUEST')"
        )
        db.commit()

    _upgrade(REVISION)

    assert not OLD_COLUMNS & _payment_columns(migration_db)
    rows = {
        row["order_no"]: row
        for row in _rows(
            migration_db,
            "SELECT order_no, provider_call_holder::text AS holder, "
            "provider_call_held_until = '2026-10-31T01:00:00Z'::timestamptz AS held_until, "
            "provider_call_attempts AS attempts, provider_call_last_error AS last_error "
            "FROM payment",
        )
    }
    assert rows["dk_old_only"]["holder"] == "6f1c1c52-8a6e-4c55-9d0b-5f3f3c1d2e4a"
    assert rows["dk_old_only"]["held_until"] is True
    assert rows["dk_old_only"]["attempts"] == 2
    assert rows["dk_old_only"]["last_error"] == "TRANSPORT"
    assert rows["dk_both"]["holder"] is None
    assert rows["dk_both"]["attempts"] == 1
    assert rows["dk_both"]["last_error"] == "INVALID_REQUEST"


def test_downgrade_restores_the_old_columns_from_the_new(migration_db):
    _upgrade(REVISION)
    _seed(migration_db)
    with psycopg.connect(migration_db) as db:
        db.execute(
            "INSERT INTO payment (party_id, credit_package_id, order_no, status, amount, "
            "provider_call_attempts, provider_call_last_error) VALUES "
            "(1, 1, 'dk_new', 'FAILED', 3300, 3, 'TRANSPORT')"
        )
        db.commit()

    _downgrade(BASE)

    assert OLD_COLUMNS <= _payment_columns(migration_db)
    assert _rows(
        migration_db,
        "SELECT prepare_attempt_count AS attempts, prepare_last_error_code AS last_error "
        "FROM payment WHERE order_no = 'dk_new'",
    ) == [{"attempts": 3, "last_error": "TRANSPORT"}]
