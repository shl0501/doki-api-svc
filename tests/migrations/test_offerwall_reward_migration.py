"""오퍼월 포스트백 지급 표와 꺼진 공급자 설정(183). PostgreSQL 이 필요하다(`MIGRATION_TEST_DATABASE_URL`)."""

import psycopg
import pytest

from tests.migrations.conftest import _downgrade, _rows, _upgrade


def test_creates_table_and_empty_provider_config(migration_db):
    _upgrade("183_offerwall_reward")
    config = _rows(
        migration_db, "SELECT value, is_public FROM app_config WHERE key = 'offerwall.providers'"
    )
    assert config == [{"value": "{}", "is_public": False}]

    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute("INSERT INTO party (id) VALUES (1)")
        connection.execute("INSERT INTO member (id, status) VALUES (1, 'active')")
        insert = (
            "INSERT INTO offerwall_reward (provider, transaction_id, member_id, credits, payload) "
            "VALUES ('pincrux', 'tx-1', 1, 100, '{\"reward\": \"100\"}')"
        )
        connection.execute(insert)
        with pytest.raises(psycopg.errors.UniqueViolation):
            connection.execute(insert)
        # 다른 공급자의 같은 거래 id 는 다른 거래다.
        connection.execute(
            "INSERT INTO offerwall_reward (provider, transaction_id, member_id, credits, payload) "
            "VALUES ('tnk', 'tx-1', 1, 100, '{}')"
        )
        # 회원과 함께 지운다.
        connection.execute("DELETE FROM member WHERE id = 1")
        assert connection.execute("SELECT count(*) FROM offerwall_reward").fetchone()[0] == 0


def test_keeps_an_operator_value(migration_db):
    _upgrade("182_unprocessed_callback")
    with psycopg.connect(migration_db, autocommit=True) as connection:
        connection.execute(
            "INSERT INTO app_config (key, value, is_public) "
            "VALUES ('offerwall.providers', '{\"pincrux\": {}}', false)"
        )
    _upgrade("183_offerwall_reward")
    rows = _rows(migration_db, "SELECT value FROM app_config WHERE key = 'offerwall.providers'")
    assert rows == [{"value": '{"pincrux": {}}'}]


def test_downgrade_drops_table_and_row(migration_db):
    _upgrade("183_offerwall_reward")
    _downgrade("182_unprocessed_callback")
    assert _rows(migration_db, "SELECT key FROM app_config WHERE key = 'offerwall.providers'") == []
    assert _rows(migration_db, "SELECT to_regclass('offerwall_reward') AS t") == [{"t": None}]
