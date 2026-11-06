"""192 — 광둥어가 빠진 앱 문구 12개를 채운다. 있는 값은 덮지 않고, downgrade 는 넣은 값만 뺀다."""

import json

import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade


def _copy(url):
    return json.loads(_rows(url, "SELECT value FROM app_config WHERE key = 'ui.copy'")[0]["value"])


def test_fills_missing_yue_only(migration_db) -> None:
    _upgrade("191_category_labels_yue")
    table = _copy(migration_db)
    table["지금"] = {**table.get("지금", {}), "yue": "依家"}  # 운영자 값
    with psycopg.connect(migration_db) as conn:
        conn.execute("UPDATE app_config SET value = %s WHERE key = 'ui.copy'", (json.dumps(table, ensure_ascii=False),))
    _upgrade("192_ui_copy_yue_gaps")
    table = _copy(migration_db)
    assert table["결제를 취소했어요."]["yue"] == "已取消付款。"
    assert table["지금"]["yue"] == "依家"  # 덮지 않는다

    _downgrade("191_category_labels_yue")
    table = _copy(migration_db)
    assert "yue" not in table.get("결제를 취소했어요.", {})
    assert table["지금"]["yue"] == "依家"
