import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "158_home_banner"
REVISION = "159_credit_records_retained"
RETAINED = [
    ("credit_history", "member_id"),
    ("credit_history", "user_credit_id"),
    ("credit_lot", "user_credit_id"),
    ("member_photo_unlock", "member_id"),
    ("member_product_purchase", "member_id"),
    ("member_special_clip_entitlement", "member_id"),
]

RULES = """
SELECT kcu.table_name, kcu.column_name, rc.delete_rule, c.is_nullable
FROM information_schema.referential_constraints rc
JOIN information_schema.key_column_usage kcu ON kcu.constraint_name = rc.constraint_name
JOIN information_schema.columns c
  ON c.table_name = kcu.table_name AND c.column_name = kcu.column_name
WHERE (kcu.table_name, kcu.column_name) IN (
  ('credit_history', 'member_id'), ('credit_history', 'user_credit_id'),
  ('credit_lot', 'user_credit_id'), ('member_photo_unlock', 'member_id'),
  ('member_product_purchase', 'member_id'), ('member_special_clip_entitlement', 'member_id')
)
ORDER BY 1, 2
"""


def _rules(url):
    return [
        (row["table_name"], row["column_name"], row["delete_rule"], row["is_nullable"])
        for row in _rows(url, RULES)
    ]


def test_credit_records_detach_from_member_and_downgrade_when_none_detached(migration_db):
    _upgrade(REVISION)
    assert _rules(migration_db) == [(t, c, "SET NULL", "YES") for t, c in RETAINED]

    _downgrade(BASE)
    assert _rules(migration_db) == [(t, c, "CASCADE", "NO") for t, c in RETAINED]


def test_downgrade_refuses_when_a_deleted_members_record_is_kept(migration_db):
    _upgrade(REVISION)
    with psycopg.connect(migration_db) as db:
        # 이 시험은 되돌리기 거부만 본다. 나머지 FK 는 PostgreSQL 탈퇴 시험이 본다.
        db.execute("SET session_replication_role = replica")
        db.execute(
            "INSERT INTO credit_lot (id, user_credit_id, credit_type, initial_amount, "
            "remaining_amount) VALUES (1, NULL, 'paid', 10, 10)"
        )
        db.execute("SET session_replication_role = DEFAULT")
        db.commit()

    with pytest.raises(Exception, match="credit_lot.user_credit_id"):
        _downgrade(BASE)
