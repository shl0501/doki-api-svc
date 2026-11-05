import json

import psycopg

from tests.migrations.conftest import _downgrade, _rows, _upgrade

BOYFRIEND = "남자친구"
PARTNER = "연인"


def _set_copy(url, table):
    with psycopg.connect(url) as connection:
        connection.execute("UPDATE app_config SET value = %s WHERE key = 'ui.copy'", (json.dumps(table),))


def _copy(url):
    (row,) = _rows(url, "SELECT value FROM app_config WHERE key = 'ui.copy'")
    return json.loads(row["value"])


def test_adds_every_language_for_partner_labels(migration_db):
    _upgrade("186_partner_ui_copy")
    table = _copy(migration_db)
    assert table[BOYFRIEND]["yue"] == "男朋友"
    assert table[PARTNER] == {
        "ko": "연인", "en": "Partner", "ja": "恋人", "hi": "पार्टनर", "es": "Pareja", "yue": "戀人",
    }
    assert table["남자친구가 되었어요.\n서로의 하루에 조금 더 가까이."]["ja"] == "彼氏になりました。\nお互いの毎日に、もう少し近く。"
    added = [texts for source, texts in table.items() if "남자친구" in source or "연인" in source]
    assert len(added) == 19
    for texts in added:
        assert set(texts) == {"ko", "en", "ja", "hi", "es", "yue"} and all(texts.values())


def test_keeps_operator_text_fills_only_empty_languages_and_downgrade_removes_only_its_values(migration_db):
    _upgrade("185_ui_copy_yue")
    operator = {"ko": "남친", "en": "BF", "yue": ""}
    _set_copy(migration_db, {BOYFRIEND: operator, "다른 화면": {"ko": "그대로"}})
    _upgrade("186_partner_ui_copy")
    table = _copy(migration_db)
    assert table[BOYFRIEND] == {"ko": "남친", "en": "BF", "ja": "彼氏", "hi": "बॉयफ़्रेंड", "es": "Novio", "yue": "男朋友"}
    assert table[PARTNER]["yue"] == "戀人"
    # 운영자가 업그레이드 뒤 고친 값은 downgrade 가 지우지 않는다.
    table[PARTNER]["en"] = "Sweetheart"
    _set_copy(migration_db, table)
    _downgrade("185_ui_copy_yue")
    assert _copy(migration_db) == {
        BOYFRIEND: {"ko": "남친", "en": "BF"},
        PARTNER: {"en": "Sweetheart"},
        "다른 화면": {"ko": "그대로"},
    }
