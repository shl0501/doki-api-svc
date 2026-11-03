"""One account selection, with explicit wire-code conversion and unset semantics."""

from dataclasses import dataclass
from typing import Literal

from app.models.member.content_locale import ContentLocale

PreferredLocale = Literal["ko-KR", "en-US", "ja-JP", "hi-IN", "es-ES", "zh-HK"]

_CONTENT_BY_PREFERRED: dict[PreferredLocale, ContentLocale] = {
    "ko-KR": "ko", "en-US": "en", "ja-JP": "ja", "hi-IN": "hi", "es-ES": "es", "zh-HK": "yue",
}
_PREFERRED_BY_CONTENT: dict[ContentLocale, PreferredLocale] = {
    "ko": "ko-KR", "en": "en-US", "ja": "ja-JP", "hi": "hi-IN", "es": "es-ES", "yue": "zh-HK",
}


@dataclass(frozen=True, slots=True)
class AccountLocale:
    preferred_locale: PreferredLocale | None
    content_locale: ContentLocale


def content_locale_for(preferred_locale: PreferredLocale | None) -> ContentLocale:
    if preferred_locale is None:
        return "ko"
    try:
        return _CONTENT_BY_PREFERRED[preferred_locale]
    except KeyError:
        raise ValueError("Unsupported account locale") from None


def preferred_locale_for(content_locale: ContentLocale) -> PreferredLocale:
    try:
        return _PREFERRED_BY_CONTENT[content_locale]
    except KeyError:
        raise ValueError("Unsupported content locale") from None


def account_locale(preferred_locale: PreferredLocale | None) -> AccountLocale:
    return AccountLocale(preferred_locale, content_locale_for(preferred_locale))


def preferred_locale_from_legacy(
    *, preferred_locale: PreferredLocale | None, content_locale: ContentLocale,
) -> PreferredLocale | None:
    """Transition only: explicit selection wins; NULL/ko remains unset."""
    converted = preferred_locale_for(content_locale)
    content_locale_for(preferred_locale)
    if preferred_locale is not None:
        return preferred_locale
    return None if content_locale == "ko" else converted
