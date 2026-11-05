"""회원 인증 없이 부를 수 있는 쓰기 라우트의 정본 목록 (ADR-0035 X8).

쓰기(POST·PUT·PATCH·DELETE) 라우트는 모두 아래 중 하나다. 계약 테스트
`tests/test_route_guard_contract.py` 가 앱 라우트 표를 순회해 이 파일과 대조한다.

1. 회원 인증 의존성(`MEMBER_AUTH_DEPENDENCIES`)이 의존성 트리에 있다.
2. 관리 경로: `require_admin_token` 이 의존성 트리에 있다.
3. 콜백·내부 경로(`CALLBACK_GUARDS`): 경로별 토큰·서명 확인 의존성이 붙어 있다.
4. DEBUG 전용 경로(`DEBUG_ONLY_WRITES`): `require_debug` 가 붙어 있다.
5. 무인증 쓰기(`UNAUTHENTICATED_WRITES`): 로그인 입구와 사전예약처럼 인증 없이
   받아야 하는 쓰기. 선택 인증(`get_optional_member_id`)도 여기로 센다.

이 목록에 줄을 더하거나 빼면 ADR-0035 X8 을 함께 고친다. 무인증 쓰기를 막는 장치는
WAF 한 계층에 두기로 했고(dev WAF 는 2026-11-04 보류), 그 규칙의 경로 목록도 이 파일이다.
"""

from __future__ import annotations

from collections.abc import Callable

from app.api.deps import get_required_member_id
from app.api.routes.admin_payments import require_admin_token
from app.api.routes.conversation_stream import get_stream_member_id
from app.api.routes.dev_chat import require_debug
from app.api.routes.internal_chat_stream import require_internal_token
from app.api.routes.offerwall import verified_offerwall_postback
from app.api.routes.payments import verified_portone_webhook_body
from app.api.routes.payments_iap import (
    require_google_rtdn_token,
    verified_apple_notification,
)

Route = tuple[str, str]  # (메서드, 경로)

#: 이 중 하나가 의존성 트리에 있으면 회원 인증 라우트다. `get_optional_member_id` 는
#: 넣지 않는다 — 토큰이 없어도 통과한다.
MEMBER_AUTH_DEPENDENCIES: tuple[Callable[..., object], ...] = (
    get_required_member_id,
    get_stream_member_id,
)

#: 관리 경로의 확인 의존성.
ADMIN_GUARD: Callable[..., object] = require_admin_token

#: 콜백·내부 경로와 그 경로의 확인 의존성.
CALLBACK_GUARDS: dict[Route, Callable[..., object]] = {
    ("POST", "/api/v1/payments/portone/webhook"): verified_portone_webhook_body,
    ("POST", "/api/v1/payments/iap/apple/notifications"): verified_apple_notification,
    ("POST", "/api/v1/payments/iap/google/rtdn"): require_google_rtdn_token,
    ("POST", "/internal/chat-stream/turns/terminal"): require_internal_token,
    # 오퍼월 네트워크의 서버 간 포스트백 — 회원 토큰이 없다. 켜진 공급자·허용 IP·공급자별
    # 시크릿 서명을 의존성이 확인한다. 같은 경로의 GET 도 같은 의존성이다(쓰기 메서드만 여기서 센다).
    ("POST", "/api/v1/offerwall/{provider}/postback"): verified_offerwall_postback,
}

#: DEBUG 에서만 열리는 쓰기. 토큰이 없으면 dev 회원으로 대신한다.
DEBUG_ONLY_WRITES: dict[Route, Callable[..., object]] = {
    ("POST", "/api/v1/dev/chat/runs/{run_id}/messages:stream"): require_debug,
}

#: 회원 인증 없이 받는 쓰기. 막는 장치는 WAF 한 계층이다(ADR-0035 X8).
UNAUTHENTICATED_WRITES: frozenset[Route] = frozenset(
    {
        # 로그인 입구 — 토큰을 만드는 쪽이라 토큰을 요구할 수 없다.
        ("POST", "/api/v1/auth/apple"),
        ("POST", "/api/v1/auth/google"),
        ("POST", "/api/v1/auth/guest"),
        ("POST", "/api/v1/auth/kakao"),
        ("POST", "/api/v1/auth/kakao/code"),
        ("POST", "/api/v1/auth/refresh"),
        ("POST", "/api/v1/auth/review"),
        # 사전예약 — 선택 인증. 로그인 없이 연락처를 받는다(F12).
        ("POST", "/api/v1/preregistrations"),
    }
)
