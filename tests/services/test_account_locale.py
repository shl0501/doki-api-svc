import pytest

from app.models.member import account_locale as locale
from app.models.member.content_locale import SUPPORTED_CONTENT_LOCALES
from app.models.member.ui_locale import SUPPORTED_UI_LOCALES

PAIRS = [("ko-KR", "ko"), ("en-US", "en"), ("ja-JP", "ja"), ("hi-IN", "hi"), ("es-ES", "es"), ("zh-HK", "yue")]


@pytest.mark.parametrize("preferred,content", PAIRS)
def test_supported_mapping_is_bidirectional(preferred, content):
    assert locale.content_locale_for(preferred) == content
    assert locale.preferred_locale_for(content) == preferred
    assert locale.account_locale(preferred) == locale.AccountLocale(preferred, content)


def test_mapping_covers_supported_languages_and_preserves_unset():
    assert {p for p, _ in PAIRS} == set(SUPPORTED_UI_LOCALES)
    assert {c for _, c in PAIRS} == set(SUPPORTED_CONTENT_LOCALES)
    assert locale.account_locale(None) == locale.AccountLocale(None, "ko")


@pytest.mark.parametrize("value", ["", "fr-FR", "hi", "HI-IN"])
def test_invalid_account_codes_are_rejected(value):
    with pytest.raises(ValueError):
        locale.content_locale_for(value)


@pytest.mark.parametrize("value", [None, "", "fr", "hi-IN", "HI"])
def test_invalid_content_codes_are_rejected(value):
    with pytest.raises(ValueError):
        locale.preferred_locale_for(value)


@pytest.mark.parametrize("preferred,content,expected", [
    ("hi-IN", "ko", "hi-IN"), ("en-US", "ja", "en-US"),
    (None, "en", "en-US"), (None, "ja", "ja-JP"),
    (None, "hi", "hi-IN"), (None, "ko", None),
])
def test_legacy_transition_preserves_explicit_and_nondefault_choices(preferred, content, expected):
    assert locale.preferred_locale_from_legacy(preferred_locale=preferred, content_locale=content) == expected
