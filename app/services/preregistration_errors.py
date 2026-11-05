"""출시 알림 사전신청(`routes/preregistrations.py`)의 업무 예외."""

from __future__ import annotations

from app.errors import BadRequest, Conflict


class PreregistrationClosed(Conflict):
    """사전신청을 받지 않는 기간이다. 409, 옛 detail 은 문장."""

    code = "PREREGISTRATION_CLOSED"
    default_message = "지금은 사전신청을 받지 않습니다."


class PrivacyConsentRequired(BadRequest):
    code = "PRIVACY_CONSENT_REQUIRED"
    default_message = "개인정보 수집·이용에 동의해야 신청할 수 있습니다."


class UnknownPreregistrationSource(BadRequest):
    code = "UNKNOWN_PREREGISTRATION_SOURCE"
    default_message = "알 수 없는 신청 경로입니다."
