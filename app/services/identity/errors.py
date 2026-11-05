"""본인인증(KCP)·성인인증 도메인의 업무 예외."""

from __future__ import annotations

from app.errors import Forbidden, Unavailable
from app.errors import ReasonedError
from app.services.payment.portone.errors import PortOneError, PortOneTransportError


class IdentityNotConfigured(Unavailable):
    """본인인증 채널이 설정되지 않았다. 503, 옛 detail 은 문장."""

    code = "IDENTITY_NOT_CONFIGURED"
    default_message = "본인인증이 설정되지 않았습니다."


class IdentityVerificationFailed(PortOneError):
    """인증이 완료되지 않았다(사용자가 중단했거나 통신사가 거절했다). 400, 옛 detail 은 문장."""

    status_code = 400
    code = "IDENTITY_VERIFICATION_FAILED"


class IdentityAlreadyClaimed(ReasonedError, PortOneError):
    """다른 회원이 이미 쓴 인증 건이다. 409, 옛 detail 은 고정 문장."""

    status_code = 409
    code = "IDENTITY_ALREADY_CLAIMED"
    default_message = "이미 사용된 인증입니다."


class IdentityLookupFailed(ReasonedError, PortOneError):
    """포트원이 인증 건 조회를 거절했다(우리 상점 것이 아니거나 없는 id). 400."""

    status_code = 400
    code = "IDENTITY_LOOKUP_FAILED"
    default_message = "본인인증 정보를 확인하지 못했습니다."


class IdentityProviderUnreachable(PortOneTransportError):
    """인증 건 조회가 닿지 않았다. 502."""

    code = "IDENTITY_PROVIDER_UNREACHABLE"
    default_message = "인증사와 통신하지 못했습니다."


class IdentityVerificationRequired(Forbidden):
    """결제 전에 휴대폰 본인인증이 필요하다. 403 `{code, message}`."""

    code = "IDENTITY_VERIFICATION_REQUIRED"
    detail_form = "object"
    default_message = "결제 전에 휴대폰 본인인증이 필요합니다."

    def __init__(self) -> None:
        super().__init__(self.default_message)


class AdultRequired(Forbidden):
    """인증했지만 연 나이 미성년이다. 403 `{code, message}`."""

    code = "ADULT_REQUIRED"
    detail_form = "object"
    default_message = "미성년 회원은 크레딧을 결제할 수 없습니다."

    def __init__(self) -> None:
        super().__init__(self.default_message)
