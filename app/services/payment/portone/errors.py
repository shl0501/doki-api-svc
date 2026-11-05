"""포트원 호출이 실패하는 세 가지 방식.

세 가지를 구분하는 이유는 **호출자가 해야 할 일이 다르기 때문**이다.

* `PortOneNotConfigured`  API 시크릿이 없다. 코드가 아니라 배포 설정의 문제다 → 503.
* `PortOneTransportError`  응답을 못 받았다. **거래가 됐는지 안 됐는지 모른다** →
  절대 실패로 단정하고 끝내면 안 된다. 조회로 확인해야 한다 → 502.
* `PortOneApiError`  응답을 받았고 그 안에서 실패라고 했다. 확실한 실패다. 유스케이스가
  자기 뜻의 예외로 바꾼다(등록 거절 400·준비 실패 502·취소 거절 400 …). 바꾸지 않고
  올라온 것은 500 이다.

가장 위험한 건 가운데다. 타임아웃을 "결제 실패"로 처리하면 카드는 승인됐는데
크레딧은 없는 상태가 만들어진다.

모두 `DomainError` 하위다(ADR-0035 X10). 결제사 오류 문장은 `reason`(로그)에만 두고
응답 `message` 는 클래스가 정한다.

## 포트원이 나이스페이와 다른 점

나이스페이는 성공·실패를 200 본문의 `resultCode` 로 알려 줬다. 포트원 V2 는
**HTTP 상태코드**로 가른다 — 200 이 아니면 본문에 `{"type": ..., "message": ...}`
가 들어온다. 그래서 `resultCode` 를 뒤지는 코드가 여기엔 없다.
"""

from __future__ import annotations

from app.errors import UpstreamFailure
from app.errors import ReasonedError


class PortOneError(UpstreamFailure):
    """포트원 연동에서 나는 모든 오류의 뿌리. 502."""

    code = "PAYMENT_PROVIDER_FAILED"
    default_message = "결제사와 통신하지 못했습니다."


class PortOneNotConfigured(ReasonedError, PortOneError):
    """PORTONE_API_SECRET / PORTONE_STORE_ID 가 비어 있다. 결제를 열 수 없다. 503."""

    status_code = 503
    code = "PAYMENT_NOT_CONFIGURED"
    default_message = "결제가 설정되지 않았습니다."


class PortOneTransportError(ReasonedError, PortOneError):
    """응답을 받지 못했다(타임아웃·연결 끊김·5xx·JSON 아님). 502.

    빌링키 결제에서 이걸 만나면 **거래 상태를 모른다**. 결제 조회로 확인하기
    전에는 실패로 적지 않는다.
    """

    code = "PAYMENT_PROVIDER_UNREACHABLE"
    default_message = "결제사와 통신하지 못했습니다."


class PortOneApiError(ReasonedError, PortOneError):
    """포트원이 4xx 로 실패를 알려 왔다.

    `error_type` 은 포트원이 정의한 오류 종류(`PAYMENT_NOT_FOUND`,
    `ALREADY_PAID`, `FORBIDDEN` …)다. 사용자에게 그대로 보여 주지 않는다 —
    유스케이스가 우리 말로 바꿔서 낸다. 바꾸지 않은 자리(결제 조회 4xx 의 `/complete`)는
    지금처럼 500 이다.

    포트원 응답의 HTTP 상태는 `provider_status`, 원문 문장은 `provider_message` 다.
    생성자 인자 `status_code` 는 포트원 상태다(응답 상태 `status_code` 와 다르다).
    """

    status_code = 500
    code = "PAYMENT_PROVIDER_REJECTED"
    default_message = "결제사가 요청을 거절했습니다."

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
        self.provider_message = message
        self.provider_status = status_code
        self.payload = payload or {}


class PortOneWebhookVerificationError(ReasonedError, PortOneError):
    """웹훅 서명이 맞지 않거나 시크릿이 없다. 위·변조이거나 우리 웹훅 시크릿이 틀렸다. 401,
    옛 detail 은 문장(콜백 확인 의존성, ADR-0035 X8)."""

    status_code = 401
    code = "WEBHOOK_SIGNATURE_INVALID"
    default_message = "웹훅 서명이 맞지 않습니다."
