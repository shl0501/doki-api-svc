import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "159_credit_records_retained"
REVISION = "160_trade_party"
TRADE = [
    ("content_report", "party_id"),
    ("credit_history", "party_id"),
    ("member_photo_unlock", "party_id"),
    ("member_product_purchase", "party_id"),
    ("member_shorts_entitlement", "party_id"),
    ("member_special_clip_entitlement", "party_id"),
    ("payment", "party_id"),
    ("user_credit", "party_id"),
]

RULES = """
SELECT kcu.table_name, kcu.column_name, ccu.table_name AS target, rc.delete_rule, c.is_nullable
FROM information_schema.referential_constraints rc
JOIN information_schema.key_column_usage kcu ON kcu.constraint_name = rc.constraint_name
JOIN information_schema.constraint_column_usage ccu ON ccu.constraint_name = rc.constraint_name
JOIN information_schema.columns c
  ON c.table_name = kcu.table_name AND c.column_name = kcu.column_name
WHERE ccu.table_name = 'party'
ORDER BY 1, 2
"""


def _seed_at_base(url: str) -> None:
    with psycopg.connect(url) as db:
        db.execute("INSERT INTO member (id, status) VALUES (7, 'active')")
        db.execute(
            "INSERT INTO credit_package (id, paid_credit, bonus_credit, price) VALUES (1, 10, 0, 100)"
        )
        db.execute(
            "INSERT INTO user_credit (id, user_id, paid_credit, free_credit, total_credit) "
            "VALUES (1, 7, 0, 0, 0)"
        )
        db.execute(
            "INSERT INTO credit_history (id, member_id, user_credit_id, change_amount) "
            "VALUES (1, 7, 1, 10)"
        )
        db.execute(
            "INSERT INTO payment (id, member_id, credit_package_id, order_no, status) "
            "VALUES (1, 7, 1, 'dk_live', 'PAID')"
        )
        # 050·159 이후 탈퇴한 회원의 기록: 회원·지갑 끈이 비어 있다.
        db.execute(
            "INSERT INTO payment (id, member_id, credit_package_id, order_no, status) "
            "VALUES (2, NULL, 1, 'dk_gone', 'PAID')"
        )
        db.execute(
            "INSERT INTO credit_lot (id, user_credit_id, credit_type, initial_amount, remaining_amount) "
            "VALUES (2, NULL, 'paid', 10, 0)"
        )
        db.execute(
            "INSERT INTO credit_history (id, member_id, user_credit_id, change_amount) "
            "VALUES (2, NULL, NULL, -10)"
        )
        # 지급 전에 환불된 스토어 거래(묘비).
        db.execute(
            "INSERT INTO payment (id, member_id, credit_package_id, provider, provider_payment_id, "
            "status, granted_paid_credit, granted_bonus_credit) "
            "VALUES (3, NULL, 1, 'apple', 'tx-1', 'CANCELLED', 0, 0)"
        )
        # 번호를 정해 넣었으니 마이그레이션이 만들 새 행 번호가 겹치지 않게 시퀀스를 넘겨 둔다.
        for table in ("user_credit", "credit_history", "credit_lot", "payment"):
            db.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), 10)")
        db.commit()


def test_trade_records_point_at_a_party_and_orphans_get_one(migration_db):
    _upgrade(BASE)
    _seed_at_base(migration_db)
    _upgrade(REVISION)

    rules = [
        (r["table_name"], r["column_name"], r["delete_rule"], r["is_nullable"])
        for r in _rows(migration_db, RULES)
    ]
    assert [(t, c) for t, c, *_ in rules] == sorted(
        TRADE + [("member", "id"), ("party_contact", "party_id")]
    )
    assert {(rule, nullable) for _, _, rule, nullable in rules} == {("CASCADE", "NO")}

    wallets = _rows(
        migration_db,
        "SELECT kcu.table_name, rc.delete_rule, c.is_nullable "
        "FROM information_schema.referential_constraints rc "
        "JOIN information_schema.key_column_usage kcu ON kcu.constraint_name = rc.constraint_name "
        "JOIN information_schema.columns c "
        "  ON c.table_name = kcu.table_name AND c.column_name = kcu.column_name "
        "WHERE kcu.column_name = 'user_credit_id' AND kcu.table_name IN ('credit_history', 'credit_lot') "
        "ORDER BY 1",
    )
    assert [tuple(w.values()) for w in wallets] == [
        ("credit_history", "CASCADE", "NO"), ("credit_lot", "CASCADE", "NO"),
    ]

    owners = {r["id"]: r["party_id"] for r in _rows(migration_db, "SELECT id, party_id FROM payment")}
    assert owners[1] == 7
    # 끈이 끊긴 기록은 「미상」 당사자 하나로 모이고, 묘비는 따로 당사자를 받는다.
    unknown = owners[2]
    assert unknown not in (7, owners[3])
    assert {r["party_id"] for r in _rows(migration_db, "SELECT party_id FROM credit_history WHERE id = 2")} == {unknown}
    (lot,) = _rows(
        migration_db,
        "SELECT w.party_id FROM credit_lot l JOIN user_credit w ON w.id = l.user_credit_id WHERE l.id = 2",
    )
    assert lot["party_id"] == unknown
    members = {r["id"] for r in _rows(migration_db, "SELECT id FROM member")}
    assert members == {7}

    # 새 당사자 번호는 기존 번호와 겹치지 않는다.
    with psycopg.connect(migration_db) as db:
        (fresh,) = db.execute("INSERT INTO party DEFAULT VALUES RETURNING id").fetchone()
        db.commit()
    assert fresh > max(7, unknown, owners[3])


def test_downgrade_restores_member_links(migration_db):
    _upgrade(BASE)
    _seed_at_base(migration_db)
    _upgrade(REVISION)
    _downgrade(BASE)

    owners = {r["id"]: r["member_id"] for r in _rows(migration_db, "SELECT id, member_id FROM payment")}
    assert owners == {1: 7, 2: None, 3: None}
    assert _rows(migration_db, "SELECT to_regclass('party') AS t") == [{"t": None}]


def test_downgrade_refuses_when_a_withdrawn_party_kept_a_report(migration_db):
    _upgrade(REVISION)
    with psycopg.connect(migration_db) as db:
        db.execute("INSERT INTO party (id) VALUES (9)")
        db.execute(
            "INSERT INTO content_report (party_id, target_type, target_id, reason, status) "
            "VALUES (9, 'character', 1, 'other', 'pending')"
        )
        db.commit()

    with pytest.raises(Exception, match="content_report"):
        _downgrade(BASE)
