from typing import Literal

ContentLocale = Literal["ko", "en", "ja"]
DEFAULT_CONTENT_LOCALE: ContentLocale = "ko"
SUPPORTED_CONTENT_LOCALES: tuple[ContentLocale, ...] = ("ko", "en", "ja")
