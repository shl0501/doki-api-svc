"""포트원 호출이 실패하는 세 가지 방식.

세 가지를 구분하는 이유는 **호출자가 해야 할 일이 다르기 때문**이다.

* `PortOneNotConfigured`  API 시크릿이 없다. 코드가 아니라 배포 설정의 문제다 → 503.
* `PortOneTransportError`  응답을 못 받았다. **거래가 됐는지 안 됐는지 모른다** →
  절대 실패로 단정하고 끝내면 안 된다. 조회로 확인해야 한다 → 502.
* `PortOneApiError`  응답을 받았고 그 안에서 실패라고 했다. 확실한 실패다 → 400/402.

가장 위험한 건 가운데다. 타임아웃을 "결제 실패"로 처리하면 카드는 승인됐는데
크레딧은 없는 상태가 만들어진다.

## 포트원이 나이스페이와 다른 점

나이스페이는 성공·실패를 200 본문의 `resultCode` 로 알려 줬다. 포트원 V2 는
**HTTP 상태코드**로 가른다 — 200 이 아니면 본문에 `{"type": ..., "message": ...}`
가 들어온다. 그래서 `resultCode` 를 뒤지는 코드가 여기엔 없다.
"""

from __future__ import annotations


class PortOneError(Exception):
    """포트원 연동에서 나는 모든 오류의 뿌리."""


class PortOneNotConfigured(PortOneError):
    """PORTONE_API_SECRET / PORTONE_STORE_ID 가 비어 있다. 결제를 열 수 없다."""


class PortOneTransportError(PortOneError):
    """응답을 받지 못했다(타임아웃·연결 끊김·5xx·JSON 아님).

    빌링키 결제에서 이걸 만나면 **거래 상태를 모른다**. 결제 조회로 확인하기
    전에는 실패로 적지 않는다.
    """


class PortOneApiError(PortOneError):
    """포트원이 4xx 로 실패를 알려 왔다.

    `type` 은 포트원이 정의한 오류 종류(`PAYMENT_NOT_FOUND`,
    `ALREADY_PAID`, `FORBIDDEN` …)다. 사용자에게 그대로 보여 주지 않는다 —
    라우트가 우리 말로 바꿔서 낸다.
    """

    def __init__(
        self,
        error_type: str,
        message: str,
        *,
        status_code: int = 0,
        payload: dict | None = None,
    ):
        super().__init__(f"[{error_type}] {message}")
        self.error_type = error_type
        self.message = message
        self.status_code = status_code
        self.payload = payload or {}


class PortOneWebhookVerificationError(PortOneError):
    """웹훅 서명이 맞지 않는다. 위·변조이거나 우리 웹훅 시크릿이 틀렸다."""
