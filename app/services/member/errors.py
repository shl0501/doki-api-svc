"""회원 도메인의 업무 예외."""

from __future__ import annotations

from app.errors import BadRequest, Conflict, Forbidden, NotFound, Unavailable


class MemberNotFound(NotFound):
    code = "MEMBER_NOT_FOUND"
    default_message = "회원을 찾을 수 없습니다."


class SignupAgeTooYoung(BadRequest):
    """만 16세 미만은 가입할 수 없다."""

    code = "SIGNUP_AGE_TOO_YOUNG"
    default_message = "만 16세 이상만 이용할 수 있습니다."


class BirthDateInvalid(BadRequest):
    code = "BIRTH_DATE_INVALID"
    default_message = "생년월일을 확인해 주세요."


class TermsVersionChanged(Conflict):
    """화면이 본 약관 버전이 지금 게시본과 다르다."""

    code = "TERMS_VERSION_CHANGED"
    default_message = "약관 버전이 변경되었습니다. 최신 약관을 확인해 주세요."


class ConsentAgeForbidden(Forbidden):
    """저장된 생년월일이 만 16세 미만이라 약관 동의를 받지 않는다."""

    code = "CONSENT_AGE_FORBIDDEN"
    default_message = "만 16세 이상만 서비스를 이용할 수 있습니다."


class ConsentDocumentsUnavailable(Unavailable):
    """거래·인증 동의에 필요한 게시 문서가 없다."""

    code = "CONSENT_DOCUMENTS_UNAVAILABLE"
    default_message = "동의 문서를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요."
