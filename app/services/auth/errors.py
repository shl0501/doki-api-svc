"""인증 실패 예외. 401 의 `WWW-Authenticate: Bearer` 는 전역 처리기가 붙인다.

옛 응답은 `detail="문장"` 이다. iOS `AuthAPI.swift` 가 소셜 로그인 401 의 detail
`"Authentication failed"` 를 문자열로 비교하므로 `AUTH_FAILED_MESSAGE` 는 바꾸지 않는다.
"""

from __future__ import annotations

from app.errors import NotFound, Unauthorized

AUTH_FAILED_MESSAGE = "Authentication failed"
LOGIN_REQUIRED_MESSAGE = "로그인이 필요합니다."
MISSING_MEMBER_MESSAGE = "회원 정보를 찾을 수 없습니다. 다시 로그인해 주세요."
REFRESH_TOKEN_INVALID_MESSAGE = "리프레시 토큰이 유효하지 않습니다."


class AuthFailed(Unauthorized):
    """토큰·소셜 자격 증명을 검증하지 못했다. 응답 문장은 부르는 쪽이 정한다
    (DEBUG 에서는 실패 이유, 운영에서는 `AUTH_FAILED_MESSAGE` 나 공개 문장)."""

    code = "AUTH_FAILED"
    default_message = AUTH_FAILED_MESSAGE


class LoginRequired(Unauthorized):
    """Bearer 토큰 없이 로그인이 필요한 자리에 왔다."""

    code = "LOGIN_REQUIRED"
    default_message = LOGIN_REQUIRED_MESSAGE


class MemberGone(Unauthorized):
    """토큰은 맞지만 회원 행이 없다(탈퇴·삭제·DB 리셋). 앱이 재로그인 경로를 타게 401."""

    code = "MEMBER_GONE"
    default_message = MISSING_MEMBER_MESSAGE


class RefreshTokenInvalid(Unauthorized):
    code = "REFRESH_TOKEN_INVALID"
    default_message = REFRESH_TOKEN_INVALID_MESSAGE


class ReviewLoginClosed(NotFound):
    """심사용 로그인 설정이 비어 있다. 문이 없는 것처럼 보이게 라우트 없음과 같은 404."""

    code = "NOT_FOUND"
    default_message = "Not Found"


class ReviewLoginInvalid(Unauthorized):
    code = "REVIEW_LOGIN_INVALID"
    default_message = "아이디 또는 비밀번호가 올바르지 않습니다."
