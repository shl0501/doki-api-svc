from typing import Literal

#: `yue` 는 홍콩 광둥어다. chat-svc 콘텐츠 언어·voice-svc Voice 언어와 같은 토큰을 쓴다.
ContentLocale = Literal["ko", "en", "ja", "hi", "es", "yue"]
DEFAULT_CONTENT_LOCALE: ContentLocale = "ko"
SUPPORTED_CONTENT_LOCALES: tuple[ContentLocale, ...] = ("ko", "en", "ja", "hi", "es", "yue")
