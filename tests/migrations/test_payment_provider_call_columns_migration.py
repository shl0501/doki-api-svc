import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "160_trade_party"
REVISION = "161_payment_provider_call"

NEW_COLUMNS = {
    "provider_call_holder",
    "provider_call_held_until",
    "provider_call_attempts",
    "provider_call_last_error",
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


def test_adds_provider_call_columns_with_the_old_values(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db) as db:
        db.execute("INSERT INTO party (id) VALUES (1)")
        db.execute(
            "INSERT INTO credit_package (id, paid_credit, bonus_credit, price) "
            "VALUES (1, 100, 10, 3300)"
        )
        db.execute(
            "INSERT INTO payment (party_id, credit_package_id, order_no, status, amount, "
            "prepare_attempt_count, prepare_claim_token, prepare_claim_until, "
            "prepare_last_error_code) VALUES "
            "(1, 1, 'dk_in_call', 'APPROVING', 3300, 2, "
            "'6f1c1c52-8a6e-4c55-9d0b-5f3f3c1d2e4a', '2026-10-31T01:00:00Z', 'TRANSPORT'), "
            "(1, 1, 'dk_idle', 'READY', 3300, 0, NULL, NULL, NULL)"
        )
        db.commit()

    _upgrade(REVISION)

    assert NEW_COLUMNS | {
        "prepare_attempt_count",
        "prepare_claim_token",
        "prepare_claim_until",
        "prepare_last_error_code",
    } <= _payment_columns(migration_db)
    rows = {
        row["order_no"]: row
        for row in _rows(
            migration_db,
            "SELECT order_no, provider_call_holder::text AS holder, "
            "provider_call_held_until = prepare_claim_until AS same_until, "
            "provider_call_held_until IS NULL AS no_until, "
            "provider_call_attempts AS attempts, provider_call_last_error AS last_error "
            "FROM payment",
        )
    }
    assert rows["dk_in_call"]["holder"] == "6f1c1c52-8a6e-4c55-9d0b-5f3f3c1d2e4a"
    assert rows["dk_in_call"]["same_until"] is True
    assert rows["dk_in_call"]["attempts"] == 2
    assert rows["dk_in_call"]["last_error"] == "TRANSPORT"
    assert rows["dk_idle"]["holder"] is None and rows["dk_idle"]["no_until"] is True
    assert rows["dk_idle"]["attempts"] == 0
    assert rows["dk_idle"]["last_error"] is None

    # 새 행은 시도 횟수 0 으로 시작한다(옛 릴리스는 새 칸을 모른다).
    with psycopg.connect(migration_db) as db:
        db.execute(
            "INSERT INTO payment (party_id, credit_package_id, order_no, status, amount) "
            "VALUES (1, 1, 'dk_old_release_insert', 'PREPARING', 3300)"
        )
        db.commit()
    assert _rows(
        migration_db,
        "SELECT provider_call_attempts AS n FROM payment "
        "WHERE order_no = 'dk_old_release_insert'",
    ) == [{"n": 0}]


def test_downgrade_drops_only_the_new_columns(migration_db):
    _upgrade(REVISION)

    _downgrade(BASE)

    columns = _payment_columns(migration_db)
    assert not NEW_COLUMNS & columns
    assert "prepare_claim_token" in columns
