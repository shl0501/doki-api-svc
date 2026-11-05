"""185 — 앱 문구 전체에 광둥어를 싣는다. 있는 값은 덮지 않고, downgrade 는 넣은 것만 뺀다."""

import importlib.util
import json
from pathlib import Path

import psycopg

from app.services.app_settings import _ui_copy
from tests.migrations.conftest import _downgrade, _rows, _upgrade

ROOT = Path(__file__).resolve().parents[2]


def _module():
    spec = importlib.util.spec_from_file_location("m185", ROOT / "alembic" / "versions" / "185_ui_copy_yue.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _copy(url):
    return json.loads(_rows(url, "SELECT value FROM app_config WHERE key = 'ui.copy'")[0]["value"])


def test_fills_yue_without_overwriting_and_downgrade_restores(migration_db) -> None:
    yue = _module().YUE
    some = next(iter(yue))
    _upgrade("184_offerwall_tnk_testers")
    before = _copy(migration_db)
    with psycopg.connect(migration_db) as conn:
        edited = {**before, some: {"ko": some, "yue": "運營者改咗"}}
        conn.execute("UPDATE app_config SET value = %s WHERE key = 'ui.copy'", (json.dumps(edited, ensure_ascii=False),))

    _upgrade("185_ui_copy_yue")
    after = _copy(migration_db)
    _ui_copy(json.dumps(after, ensure_ascii=False))  # 운영 검증을 통과한다
    assert after[some]["yue"] == "運營者改咗"
    assert all(after[k].get("yue") for k in yue)
    # 180 이 넣은 다른 언어 값은 그대로다.
    for key, texts in before.items():
        for lang, text in texts.items():
            assert after[key][lang] == text

    _downgrade("184_offerwall_tnk_testers")
    restored = _copy(migration_db)
    assert restored[some]["yue"] == "運營者改咗"
    assert set(restored) == set(edited)


def test_placeholders_survive_translation() -> None:
    import re

    for key, text in _module().YUE.items():
        for token in re.findall(r"\{[a-z]+\}|%[ds]", key):
            assert token in text, (key, text)
