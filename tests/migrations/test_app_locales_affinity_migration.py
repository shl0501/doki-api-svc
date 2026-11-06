import json

from app.services import app_settings
from tests.migrations.conftest import _downgrade, _rows, _upgrade


def _config(url):
    return {r["key"]: (r["value"], r["is_public"]) for r in _rows(url, "SELECT key, value, is_public FROM app_config")}


def test_production_offers_the_five_app_languages(migration_db, monkeypatch):
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.dokilabs.com")
    _upgrade("189_app_locales_affinity_copy")
    config = _config(migration_db)
    value, public = config["app.locales"]
    assert public is True
    locales = app_settings.APP_LOCALES.parse(value)
    assert [item["tag"] for item in locales] == ["ko-KR", "en-US", "ja-JP", "hi-IN", "es-ES"]
    assert config["game.affinity_hidden_after_turns"] == ("7", True)
    categories = app_settings.AFFINITY_CATEGORIES.parse(config["game.affinity_categories"][0])
    assert set(categories) == {"INTEREST", "CARE", "CHARM", "SINCERITY", "CERTAINTY"}
    assert categories["CARE"]["yue"] == "體貼"


def test_dev_also_offers_cantonese(migration_db, monkeypatch):
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.dev.dokilabs.com")
    _upgrade("189_app_locales_affinity_copy")
    locales = json.loads(_config(migration_db)["app.locales"][0])
    assert locales[-1] == {"tag": "zh-HK", "label": "廣東話", "content_locale": "yue", "device": ["zh-HK", "zh-MO", "yue"]}


def test_downgrade_removes_rows(migration_db, monkeypatch):
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.dokilabs.com")
    _upgrade("189_app_locales_affinity_copy")
    _downgrade("188_redesign_switches_on")
    config = _config(migration_db)
    assert not {"app.locales", "game.affinity_hidden_after_turns", "game.affinity_categories"} & set(config)
