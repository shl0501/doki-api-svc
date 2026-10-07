import psycopg
import pytest

from app.services import app_settings
from tests.migrations.conftest import _downgrade, _rows, _upgrade


BASE = "123_overseas_package_prices"
REVISION = "124_web_free_limits"


def _free_entitlement(url: str) -> None:
    """웹 무료로 연 소장 행 하나(가격 0, 원장 없음). FK 그래프는 라우트 시험이 본다."""
    with psycopg.connect(url) as db:
        db.execute("SET session_replication_role = replica")
        db.execute(
            "INSERT INTO member_special_clip_entitlement "
            "(id, member_id, character_action_id, credit_history_id, idempotency_key, "
            "credit_price, spent_paid_credit, spent_free_credit) "
            "VALUES (1, 1, 1, NULL, 'web-free-1', 0, 0, 0)"
        )
        db.execute("SET session_replication_role = DEFAULT")
        db.commit()


def test_upgrade_seeds_public_limits(migration_db):
    _upgrade(REVISION)

    rows = _rows(
        migration_db,
        "SELECT key, value, is_public FROM app_config WHERE key LIKE 'web.daily_%' ORDER BY key",
    )
    assert rows == [
        {"key": "web.daily_call_replies", "value": "100", "is_public": True},
        {"key": "web.daily_free_photo_unlocks", "value": "30", "is_public": True},
        {"key": "web.daily_free_special_clips", "value": "30", "is_public": True},
    ]
    assert app_settings.WEB_DAILY_CALL_REPLIES.parse(rows[0]["value"]) == 100


def test_upgrade_keeps_operator_values(migration_db):
    _upgrade(BASE)
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO app_config (key, value, is_public, description) "
            "VALUES ('web.daily_call_replies', '7', true, 'x')"
        )

    _upgrade(REVISION)

    assert _rows(
        migration_db, "SELECT value FROM app_config WHERE key = 'web.daily_call_replies'"
    ) == [{"value": "7"}]


def test_upgrade_adds_the_turn_index_and_accepts_free_entitlements(migration_db):
    _upgrade(REVISION)

    assert _rows(
        migration_db,
        "SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_chat_stream_turn_member_created'",
    ) == [
        {
            "indexdef": "CREATE INDEX ix_chat_stream_turn_member_created "
            "ON public.chat_stream_turn USING btree (member_id, created_at)"
        }
    ]
    _free_entitlement(migration_db)
    assert _rows(
        migration_db,
        "SELECT credit_price, credit_history_id FROM member_special_clip_entitlement",
    ) == [{"credit_price": 0, "credit_history_id": None}]

    # 가격이 0 이어도 차감 합계 제약은 그대로 선다.
    with psycopg.connect(migration_db) as db:
        db.execute("SET session_replication_role = replica")
        with pytest.raises(psycopg.errors.CheckViolation):
            db.execute(
                "INSERT INTO member_special_clip_entitlement "
                "(id, member_id, character_action_id, credit_history_id, idempotency_key, "
                "credit_price, spent_paid_credit, spent_free_credit) "
                "VALUES (2, 1, 2, NULL, 'web-free-2', 0, 1, 0)"
            )


def test_downgrade_drops_free_rows_and_restores_constraints(migration_db):
    _upgrade(REVISION)
    _free_entitlement(migration_db)

    _downgrade(BASE)

    assert _rows(
        migration_db, "SELECT count(*) AS n FROM member_special_clip_entitlement"
    ) == [{"n": 0}]
    assert _rows(
        migration_db,
        "SELECT is_nullable FROM information_schema.columns "
        "WHERE table_name = 'member_special_clip_entitlement' AND column_name = 'credit_history_id'",
    ) == [{"is_nullable": "NO"}]
    assert _rows(
        migration_db,
        "SELECT pg_get_constraintdef(oid) AS def FROM pg_constraint "
        "WHERE conname = 'ck_special_clip_entitlement_price'",
    ) == [{"def": "CHECK ((credit_price > 0))"}]
    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM pg_indexes WHERE indexname = 'ix_chat_stream_turn_member_created'",
    ) == [{"n": 0}]
    assert _rows(
        migration_db,
        "SELECT count(*) AS n FROM app_config WHERE key IN "
        "('web.daily_call_replies','web.daily_free_photo_unlocks','web.daily_free_special_clips')",
    ) == [{"n": 0}]
