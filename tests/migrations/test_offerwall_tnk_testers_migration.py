"""184 — TNK 를 테스터 계정에만 켠다. 테스터가 없으면 켜지 않고, 운영자 값은 덮지 않는다."""

import json

import psycopg

from app.services.credit import offerwall
from tests.migrations.conftest import _downgrade, _rows, _upgrade

KEY = "offerwall.providers"


def _value(url):
    return _rows(url, f"SELECT value FROM app_config WHERE key = '{KEY}'")[0]["value"]


def test_enables_tnk_only_for_the_tester(migration_db) -> None:
    _upgrade("183_offerwall_reward")
    with psycopg.connect(migration_db) as conn:
        conn.execute("INSERT INTO party (id) VALUES (501), (502), (503)")
        conn.execute("INSERT INTO member (id, email, status) VALUES (501, 'SHLee050105010501@gmail.com', 'active'), "
                     "(502, 'shl0501@users.noreply.github.com', 'guest'), (503, 'other@example.com', 'active')")
    _upgrade("184_offerwall_tnk_testers")
    providers = offerwall.parse_providers(_value(migration_db))
    tnk = providers["tnk"]
    assert tnk.enabled and tnk.test_member_ids == frozenset({501})
    assert tnk.secret_position == "prefix" and tnk.sign_fields == ("md_user_nm", "seq_id")
    _downgrade("183_offerwall_reward")
    assert _value(migration_db) == "{}"


def test_no_tester_leaves_it_off(migration_db) -> None:
    _upgrade("184_offerwall_tnk_testers")
    assert _value(migration_db) == "{}"


def test_operator_value_is_kept(migration_db) -> None:
    _upgrade("183_offerwall_reward")
    with psycopg.connect(migration_db) as conn:
        conn.execute("INSERT INTO party (id) VALUES (501)")
        conn.execute("INSERT INTO member (id, email, status) VALUES (501, 'shl0501@users.noreply.github.com', 'active')")
        conn.execute(f"UPDATE app_config SET value = %s WHERE key = '{KEY}'", (json.dumps({"x": 1}),))
    _upgrade("184_offerwall_tnk_testers")
    assert json.loads(_value(migration_db)) == {"x": 1}
