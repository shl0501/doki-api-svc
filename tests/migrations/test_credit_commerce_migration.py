import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "081_payment_outbox"
REVISION = "082_credit_commerce"


def test_credit_commerce_upgrade_backfills_paid_shorts_and_downgrades_when_empty(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db) as db:
        db.execute("INSERT INTO member (id, status) VALUES (1, 'active')")
        db.execute(
            "INSERT INTO character (id, character_uid, name, is_active) "
            "VALUES (1, gen_random_uuid(), 'Vivian', true)"
        )
        db.execute("INSERT INTO media (id, media_type) VALUES (1, 'video')")
        db.execute(
            "INSERT INTO shorts (id, character_id, media_id, access_tier, unlock_cost) "
            "VALUES (10, 1, 1, 'paid', 30)"
        )
        db.commit()

    _upgrade(REVISION)
    assert _rows(migration_db, "SELECT code, credit_price FROM product") == [
        {"code": "legacy-shorts-10", "credit_price": 30}
    ]
    assert _rows(
        migration_db,
        "SELECT shorts_id, is_primary_offer FROM product_shorts",
    ) == [{"shorts_id": 10, "is_primary_offer": True}]
    assert _rows(
        migration_db,
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_name IN ('credit_lot_movement','member_product_purchase',"
        "'member_shorts_entitlement') ORDER BY table_name",
    ) == [
        {"table_name": "credit_lot_movement"},
        {"table_name": "member_product_purchase"},
        {"table_name": "member_shorts_entitlement"},
    ]

    _downgrade(BASE)
    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM information_schema.tables WHERE table_name = 'product'",
    ) == [{"n": 0}]


def test_credit_commerce_downgrade_refuses_to_drop_purchases(migration_db):
    _upgrade(REVISION)
    with psycopg.connect(migration_db) as db:
        # Full purchase FK graph is intentionally covered by route tests. The guard itself only
        # needs to observe a row, so temporarily disable triggers in the isolated migration DB.
        db.execute("SET session_replication_role = replica")
        db.execute(
            "INSERT INTO member_product_purchase "
            "(id, member_id, product_id, credit_history_id, idempotency_key, status, "
            "product_code, product_name, credit_price, price_version, spent_paid_credit, spent_free_credit) "
            "VALUES (1, 1, 1, 1, 'migration-guard', 'COMPLETED', 'x', 'x', 1, 1, 1, 0)"
        )
        db.execute("SET session_replication_role = DEFAULT")
        db.commit()
    try:
        _downgrade(BASE)
    except RuntimeError as exc:
        assert "purchases exist" in str(exc)
    else:
        raise AssertionError("downgrade must not discard purchases")
