"""요청을 보낸 클라이언트 플랫폼 — 성인 콘텐츠의 "웹 전용" 축.

성인 등급 콘텐츠는 **웹에서만** 판다. 앱(iOS·AND)은 심사(App Store 1.1.4) 때문에
성인인증을 마친 회원에게도 성인 콘텐츠를 내보내지 않는다. 그 구분을 요청 헤더
`X-Client-Platform` 으로 한다 — 웹 프론트만 `web` 을 보내고, 앱·구버전·심사 빌드는
아무것도 보내지 않으므로 **기본이 차단**이다(fail closed).

헤더는 위조할 수 있다. 이 축은 보안 경계가 아니라 **스토어 정책 경계**다 — 앱이
스스로 `web` 을 보내지 않는 한 성인 콘텐츠가 앱 화면에 나타나지 않는다는 것을
서버가 보장하는 장치이고, 미성년 차단은 여전히 본인인증(identity)이 맡는다.

값은 contextvar 에 담아 요청 처리 전체(서비스 계층 포함)에서 읽는다. 미들웨어가
요청마다 새로 쓰므로 요청 간에 새지 않는다.
"""

from __future__ import annotations

from contextvars import ContextVar

CLIENT_PLATFORM_HEADER = "X-Client-Platform"
PLATFORM_WEB = "web"
PLATFORM_ANDROID = "android"
PLATFORM_IOS = "ios"
#: 모르는 플랫폼. 앱 규칙(성인 차단)으로 떨어진다.
PLATFORM_UNKNOWN = ""
_KNOWN_PLATFORMS = frozenset({PLATFORM_WEB, PLATFORM_ANDROID, PLATFORM_IOS})

_client_platform: ContextVar[str] = ContextVar("client_platform", default=PLATFORM_UNKNOWN)


def normalize_platform(value: str | None) -> str:
    """플랫폼 표식 하나를 어휘 넷(web·android·ios·모름) 중 하나로. 요청 헤더와 기기 행이 같이 쓴다."""
    platform = (value or "").strip().lower()
    return platform if platform in _KNOWN_PLATFORMS else PLATFORM_UNKNOWN


def current_client_platform() -> str:
    return _client_platform.get()


def set_client_platform(value: str | None) -> None:
    _client_platform.set(normalize_platform(value))


def client_is_web() -> bool:
    """성인 콘텐츠를 받을 수 있는 플랫폼인가. 헤더가 없으면 아니다."""
    return _client_platform.get() == PLATFORM_WEB


def client_is_android() -> bool:
    """안드로이드 앱 요청인가.

    새 빌드는 `X-Client-Platform: android` 를 보낸다. 헤더가 없던 빌드는 OkHttp 기본
    User-Agent(`okhttp/…`)로 알아본다 — iOS(URLSession)·웹은 그 값을 쓰지 않는다.
    """
    return _client_platform.get() == PLATFORM_ANDROID


def client_gets_special_actions() -> bool:
    """통화 특별행동(스페셜 탭 포함)을 웹과 똑같이 받는가 — 웹과 안드로이드.

    iOS 는 App Store 1.1.4 때문에 스페셜(`private`) 분류와 앱 숨김 파일을 받지 않는다.
    성인 등급 소비는 여전히 웹 전용이다(`content_access.require_audience_access`).
    """
    return _client_platform.get() in (PLATFORM_WEB, PLATFORM_ANDROID)


def _platform_from_headers(headers) -> str:
    platform = b""
    agent = b""
    for key, value in headers or ():
        if key == b"x-client-platform":
            platform = value
        elif key == b"user-agent":
            agent = value
    if platform.strip():
        return platform.decode("latin-1")
    if agent.lower().startswith(b"okhttp/"):
        return PLATFORM_ANDROID
    return ""


class ClientPlatformMiddleware:
    """요청 헤더의 플랫폼 표식을 contextvar 로 옮기는 순수 ASGI 미들웨어."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            set_client_platform(_platform_from_headers(scope.get("headers")))
        await self.app(scope, receive, send)
