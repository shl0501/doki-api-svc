"""앱이 읽는 언어 목록·호감도 설정의 모양 검사."""

import json

import pytest

from app.services import app_settings


def _locale(tag, label, content, device=None):
    item = {"tag": tag, "label": label, "content_locale": content}
    if device is not None:
        item["device"] = device
    return item


def test_app_locales_accepts_supported_languages_in_order():
    raw = json.dumps([_locale("zh-HK", "廣東話", "yue", ["zh-HK", "yue"]), _locale("ko-KR", "한국어", "ko")])
    assert [item["tag"] for item in app_settings.APP_LOCALES.parse(raw)] == ["zh-HK", "ko-KR"]


@pytest.mark.parametrize(
    "value",
    [
        [],
        [_locale("fr-FR", "Français", "fr")],
        [_locale("zh-HK", "廣東話", "zh")],
        [_locale("ko-KR", "", "ko")],
        [_locale("ko-KR", "한국어", "ko"), _locale("ko-KR", "한국어", "ko")],
        [_locale("ko-KR", "한국어", "ko", "ko")],
    ],
)
def test_app_locales_rejects_bad_rows(value):
    with pytest.raises(ValueError):
        app_settings.APP_LOCALES.parse(json.dumps(value))


def test_affinity_categories_need_upper_codes_ko_labels_and_known_languages():
    ok = app_settings.AFFINITY_CATEGORIES.parse('{"CARE": {"ko": "배려", "yue": "體貼"}}')
    assert ok["CARE"]["yue"] == "體貼"
    for bad in ('{}', '{"care": {"ko": "배려"}}', '{"CARE": {"en": "Care"}}', '{"CARE": {"ko": "배려", "fr": "Soin"}}'):
        with pytest.raises(ValueError):
            app_settings.AFFINITY_CATEGORIES.parse(bad)
