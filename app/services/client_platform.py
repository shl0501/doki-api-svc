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

_client_platform: ContextVar[str] = ContextVar("client_platform", default="")


def set_client_platform(value: str | None) -> None:
    _client_platform.set((value or "").strip().lower())


def client_is_web() -> bool:
    """성인 콘텐츠를 받을 수 있는 플랫폼인가. 헤더가 없으면 아니다."""
    return _client_platform.get() == PLATFORM_WEB


class ClientPlatformMiddleware:
    """요청 헤더의 플랫폼 표식을 contextvar 로 옮기는 순수 ASGI 미들웨어."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http":
            raw = b""
            for key, value in scope.get("headers") or ():
                if key == b"x-client-platform":
                    raw = value
                    break
            set_client_platform(raw.decode("latin-1"))
        await self.app(scope, receive, send)
