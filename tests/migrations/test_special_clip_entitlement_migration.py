import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "096_member_preferred_locale_ja"
REVISION = "097_special_clip_entitlement"


def test_special_clip_entitlement_upgrade_seeds_price_and_downgrades_when_empty(
    migration_db,
):
    _upgrade(REVISION)

    assert _rows(
        migration_db,
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_name = 'member_special_clip_entitlement'",
    ) == [{"table_name": "member_special_clip_entitlement"}]
    assert _rows(
        migration_db,
        "SELECT key, value FROM app_config WHERE key = 'price.call_action_cost'",
    ) == [{"key": "price.call_action_cost", "value": "10"}]

    _downgrade(BASE)
    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM information_schema.tables "
        "WHERE table_name = 'member_special_clip_entitlement'",
    ) == [{"n": 0}]
    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM app_config WHERE key = 'price.call_action_cost'",
    ) == [{"n": 0}]


def test_special_clip_entitlement_downgrade_refuses_to_drop_purchases(migration_db):
    _upgrade(REVISION)
    with psycopg.connect(migration_db) as db:
        # The route tests cover the complete FK graph. This isolated migration test only
        # needs a valid-shaped purchase row to exercise the destructive downgrade guard.
        db.execute("SET session_replication_role = replica")
        db.execute(
            "INSERT INTO member_special_clip_entitlement "
            "(id, member_id, character_action_id, credit_history_id, idempotency_key, "
            "credit_price, spent_paid_credit, spent_free_credit) "
            "VALUES (1, 1, 1, 1, 'migration-guard', 1, 1, 0)"
        )
        db.execute("SET session_replication_role = DEFAULT")
        db.commit()

    try:
        _downgrade(BASE)
    except RuntimeError as exc:
        assert "purchases exist" in str(exc)
    else:
        raise AssertionError("downgrade must not discard special clip purchases")
