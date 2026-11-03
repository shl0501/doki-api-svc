import json

import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade

SHEET_TITLE = "매일 더 가까이, PING"


def _set_copy(url, table):
    with psycopg.connect(url) as connection:
        connection.execute("UPDATE app_config SET value = %s WHERE key = 'ui.copy'", (json.dumps(table),))


def _copy(url):
    (row,) = _rows(url, "SELECT value FROM app_config WHERE key = 'ui.copy'")
    return json.loads(row["value"])


def test_adds_every_language_for_subscription_screens(migration_db):
    _upgrade("180_subscription_ui_copy")
    table = _copy(migration_db)
    assert table[SHEET_TITLE]["yue"] == "每日更貼近，PING"
    for texts in table.values():
        assert set(texts) == {"ko", "en", "ja", "hi", "es", "yue"} and all(texts.values())


def test_keeps_operator_text_and_downgrade_removes_only_untouched_rows(migration_db):
    _upgrade("179_google_subscriptions")
    operator = {"ko": "운영자 문구", "en": "Operator"}
    _set_copy(migration_db, {"구매 복원": operator, "다른 화면": {"ko": "그대로"}})
    _upgrade("180_subscription_ui_copy")
    assert _copy(migration_db)["구매 복원"] == operator
    _downgrade("179_google_subscriptions")
    table = _copy(migration_db)
    assert table == {"구매 복원": operator, "다른 화면": {"ko": "그대로"}}
