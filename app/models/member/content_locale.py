from typing import Literal

ContentLocale = Literal["ko", "en", "ja", "hi"]
DEFAULT_CONTENT_LOCALE: ContentLocale = "ko"
SUPPORTED_CONTENT_LOCALES: tuple[ContentLocale, ...] = ("ko", "en", "ja", "hi")
