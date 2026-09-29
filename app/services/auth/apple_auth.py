from functools import lru_cache
from typing import Any, Dict

import jwt
from jwt import PyJWKClient, PyJWTError

from app.config import get_settings
from app.services.auth.auth_logging import jwt_payload_preview, logger

APPLE_JWKS_URL = "https://appleid.apple.com/auth/keys"
APPLE_ISSUER = "https://appleid.apple.com"
AUTH_FAILED_MESSAGE = "Authentication failed"


@lru_cache
def _get_jwks_client() -> PyJWKClient:
    return PyJWKClient(APPLE_JWKS_URL, cache_keys=True)


def _raise_auth_failed() -> None:
    from fastapi import HTTPException, status

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=AUTH_FAILED_MESSAGE,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _auth_failed_detail(reason: str) -> None:
    from fastapi import HTTPException, status

    settings = get_settings()
    detail = reason if settings.debug else AUTH_FAILED_MESSAGE
    logger.warning("apple verify failed | %s", reason)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def verify_apple_id_token(id_token: str) -> Dict[str, Any]:
    settings = get_settings()
    preview = jwt_payload_preview(id_token)
    logger.info(
        "apple verify start | expected_aud=%s jwt_preview=%s",
        settings.apple_audiences,
        preview,
    )

    try:
        signing_key = _get_jwks_client().get_signing_key_from_jwt(id_token)
        claims = jwt.decode(
            id_token,
            signing_key.key,
            algorithms=["RS256"],
            issuer=APPLE_ISSUER,
            leeway=settings.jwt_clock_skew_seconds,
            options={
                "verify_aud": False,
                "require": ["exp", "sub", "iss"],
            },
        )
    except PyJWTError as error:
        _auth_failed_detail(f"Apple token invalid: {type(error).__name__}: {error}")

    audience = claims.get("aud")
    if isinstance(audience, str):
        audiences = [audience]
    elif isinstance(audience, list):
        audiences = audience
    else:
        _auth_failed_detail("Apple token missing audience")

    if not set(settings.apple_audiences) & set(audiences):
        _auth_failed_detail(
            f"Apple audience mismatch: expected {settings.apple_audiences}, got {audiences}"
        )

    logger.info("apple verify success | sub=%s aud=%s", claims.get("sub"), claims.get("aud"))
    return claims
