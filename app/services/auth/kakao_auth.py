from typing import Any, Dict

import httpx
from fastapi import HTTPException, status

from app.config import get_settings
from app.services.auth.auth_logging import logger

KAKAO_USER_ME_URL = "https://kapi.kakao.com/v2/user/me"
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
