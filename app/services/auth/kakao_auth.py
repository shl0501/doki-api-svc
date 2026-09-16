from typing import Any, Dict

import httpx
from fastapi import HTTPException, status

from app.config import get_settings
from app.services.auth.auth_logging import logger

KAKAO_USER_ME_URL = "https://kapi.kakao.com/v2/user/me"
KAKAO_TOKEN_URL = "https://kauth.kakao.com/oauth/token"
AUTH_FAILED_MESSAGE = "Authentication failed"


def _raise_auth_failed(reason: str) -> None:
    settings = get_settings()
    detail = reason if settings.debug else AUTH_FAILED_MESSAGE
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

    form = {
        "grant_type": "authorization_code",
        "client_id": settings.kakao_rest_api_key,
        "redirect_uri": redirect_uri,
        "code": code,
    }
    if settings.kakao_client_secret:
        form["client_secret"] = settings.kakao_client_secret

    try:
        async with httpx.AsyncClient(timeout=10.0) as http:
            response = await http.post(
                KAKAO_TOKEN_URL,
                headers={"Content-Type": "application/x-www-form-urlencoded;charset=utf-8"},
                data=form,
            )
    except httpx.HTTPError as error:
        _raise_auth_failed(f"Kakao token endpoint unreachable: {type(error).__name__}: {error}")

    if response.status_code != 200:
        _raise_auth_failed(f"Kakao code invalid: status={response.status_code}")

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
        async with httpx.AsyncClient(timeout=10.0) as http:
            response = await http.get(
                KAKAO_USER_ME_URL,
                headers={"Authorization": f"Bearer {access_token}"},
            )
    except httpx.HTTPError as error:
        _raise_auth_failed(f"Kakao API unreachable: {type(error).__name__}: {error}")

    if response.status_code != 200:
        _raise_auth_failed(f"Kakao token invalid: status={response.status_code}")

    try:
        data = response.json()
    except ValueError as error:
        _raise_auth_failed(f"Kakao response not JSON: {error}")

    kakao_id = data.get("id")
    if not kakao_id:
        _raise_auth_failed("Kakao response missing id")

    account = data.get("kakao_account") or {}
    profile = account.get("profile") or {}

    claims = {
        "sub": str(kakao_id),
        "email": account.get("email"),
        "name": profile.get("nickname"),
    }
    logger.info("kakao verify success | sub=%s", claims["sub"])
    return claims
