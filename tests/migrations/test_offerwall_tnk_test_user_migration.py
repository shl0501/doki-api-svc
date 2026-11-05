"""187 — tnk 공급자에 test_user_prefix 를 더하고, downgrade 는 뺀다. tnk 가 없으면 그대로."""

import json

import psycopg

from app.services.credit import offerwall
from tests.migrations.conftest import _downgrade, _rows, _upgrade


def _value(url):
    return _rows(url, "SELECT value FROM app_config WHERE key = 'offerwall.providers'")[0]["value"]


def test_adds_prefix_to_tnk(migration_db) -> None:
    _upgrade("186_partner_ui_copy")
    tnk = {"enabled": True, "user_param": "md_user_nm", "txn_param": "seq_id", "reward_param": "pay_pnt",
           "sign_param": "md_chk", "sign_fields": ["md_user_nm", "seq_id"], "sign_algo": "md5",
           "secret_position": "prefix", "max_reward": 5000, "test_member_ids": [1]}
    with psycopg.connect(migration_db) as conn:
        conn.execute("UPDATE app_config SET value = %s WHERE key = 'offerwall.providers'", (json.dumps({"tnk": tnk}),))
    _upgrade("187_offerwall_tnk_test_user")
    assert offerwall.parse_providers(_value(migration_db))["tnk"].test_user_prefix == "TNK_TEST"
    _downgrade("186_partner_ui_copy")
    assert "test_user_prefix" not in json.loads(_value(migration_db))["tnk"]


def test_without_tnk_nothing_changes(migration_db) -> None:
    _upgrade("187_offerwall_tnk_test_user")
    assert _value(migration_db) == "{}"
