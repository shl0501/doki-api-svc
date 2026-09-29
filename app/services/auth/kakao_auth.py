from typing import Any, Dict

import httpx
from fastapi import HTTPException, status

from app.config import get_settings
from app.services.auth.auth_logging import logger

KAKAO_USER_ME_URL = "https://kapi.kakao.com/v2/user/me"
KAKAO_TOKEN_URL = "https://kauth.kakao.com/oauth/token"
AUTH_FAILED_MESSAGE = "Authentication failed"
KAKAO_HTTP_TIMEOUT_SECONDS = 10.0
KAKAO_REDIRECT_MESSAGE = "허용되지 않은 로그인 경로입니다."
KAKAO_CODE_EXPIRED_MESSAGE = "카카오 인증이 만료되었거나 이미 처리되었습니다. 다시 로그인해 주세요."
KAKAO_CONFIGURATION_MESSAGE = "카카오 로그인 설정에 문제가 있습니다. 잠시 후 다시 시도해 주세요."
KAKAO_TOKEN_FAILURE_MESSAGE = "카카오 토큰 발급에 실패했습니다."
KAKAO_PROFILE_FAILURE_MESSAGE = "카카오 사용자 정보를 확인하지 못했습니다."


def _raise_auth_failed(reason: str, *, public_message: str | None = None) -> None:
    settings = get_settings()
    detail = reason if settings.debug else (public_message or AUTH_FAILED_MESSAGE)
    logger.warning("kakao verify failed | %s", reason)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def exchange_kakao_authorization_code(code: str, redirect_uri: str) -> str:
    """Exchange the browser authorization code without exposing Kakao server credentials."""
    settings = get_settings()
    if not settings.kakao_rest_api_key:
        _raise_auth_failed("Kakao REST API key configuration missing")
    # 목록이 비는 것은 개발 모드뿐이다(운영은 부팅이 거절한다). 그때는 검사하지 않는다.
    allowed = settings.kakao_allowed_redirect_uri_set
    if allowed and redirect_uri not in allowed:
        _raise_auth_failed(
            "Kakao redirect_uri is not in KAKAO_ALLOWED_REDIRECT_URIS",
            public_message=KAKAO_REDIRECT_MESSAGE,
        )

    form = {
        "grant_type": "authorization_code",
        "client_id": settings.kakao_rest_api_key,
        "redirect_uri": redirect_uri,
        "code": code,
    }
    if settings.kakao_client_secret:
        form["client_secret"] = settings.kakao_client_secret

    try:
        async with httpx.AsyncClient(timeout=KAKAO_HTTP_TIMEOUT_SECONDS) as http:
            response = await http.post(
                KAKAO_TOKEN_URL,
                headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"},
                data=form,
            )
    except httpx.HTTPError as error:
        _raise_auth_failed(f"Kakao token endpoint unreachable: {type(error).__name__}: {error}")

    if response.status_code != 200:
        # Kakao's description can contain the submitted authorization code. Log and expose only
        # the documented error identifier; never copy the raw response into logs or HTTP output.
        try:
            error_body = response.json()
        except ValueError:
            error_body = {}
        kakao_error = error_body.get("error") if isinstance(error_body, dict) else None
        kakao_code = error_body.get("error_code") if isinstance(error_body, dict) else None
        reason = (
            f"Kakao code invalid: status={response.status_code} "
            f"error={kakao_error or 'unknown'} code={kakao_code or 'unknown'}"
        )
        if kakao_code == "KOE320":
            _raise_auth_failed(reason, public_message=KAKAO_CODE_EXPIRED_MESSAGE)
        if kakao_code in {"KOE010", "KOE101"}:
            _raise_auth_failed(reason, public_message=KAKAO_CONFIGURATION_MESSAGE)
        safe_code = kakao_code if isinstance(kakao_code, str) and kakao_code.startswith("KOE") else None
        public_message = KAKAO_TOKEN_FAILURE_MESSAGE
        if safe_code:
            public_message = f"{public_message} ({safe_code})"
        _raise_auth_failed(reason, public_message=public_message)

    try:
        data = response.json()
    except ValueError as error:
        _raise_auth_failed(f"Kakao token response not JSON: {error}")

    access_token = data.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        _raise_auth_failed("Kakao token response missing access_token")
    return access_token


async def verify_kakao_access_token(access_token: str) -> Dict[str, Any]:
    """카카오 access token을 /v2/user/me로 검증하고 표준 claims를 반환한다.

    카카오는 JWT id_token이 아닌 OAuth access token을 사용하므로 google·apple과 달리
    카카오 API를 호출해 토큰을 검증한다. 반환값은 _login 헬퍼가 기대하는
    {"sub", "email", "name"} claims dict 형태로 맞춘다.
    """
    logger.info("kakao verify start")

    try:
        async with httpx.AsyncClient(timeout=KAKAO_HTTP_TIMEOUT_SECONDS) as http:
            response = await http.get(
                KAKAO_USER_ME_URL,
                headers={"Authorization": f"Bearer {access_token}"},
            )
    except httpx.HTTPError as error:
        _raise_auth_failed(f"Kakao API unreachable: {type(error).__name__}: {error}")

    if response.status_code != 200:
        _raise_auth_failed(
            f"Kakao token invalid: status={response.status_code}",
            public_message=f"{KAKAO_PROFILE_FAILURE_MESSAGE} (HTTP {response.status_code})",
        )

    try:
        data = response.json()
    except ValueError as error:
        _raise_auth_failed(f"Kakao response not JSON: {error}")

    kakao_id = data.get("id")
    if not kakao_id:
        _raise_auth_failed(
            "Kakao response missing id",
            public_message=KAKAO_PROFILE_FAILURE_MESSAGE,
        )

    account = data.get("kakao_account") or {}
    profile = account.get("profile") or {}

    claims = {
        "sub": str(kakao_id),
        "email": account.get("email"),
        "name": profile.get("nickname"),
    }
    logger.info("kakao verify success | sub=%s", claims["sub"])
    return claims
