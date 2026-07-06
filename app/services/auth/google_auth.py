from functools import lru_cache
from typing import Any, Dict

import jwt
from fastapi import HTTPException, status
from jwt import PyJWKClient, PyJWTError

from app.config import get_settings
from app.services.auth.auth_logging import jwt_payload_preview, logger

GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")
AUTH_FAILED_MESSAGE = "Authentication failed"


@lru_cache
def _get_jwks_client() -> PyJWKClient:
    return PyJWKClient(GOOGLE_JWKS_URL, cache_keys=True)


def _raise_auth_failed(reason: str) -> None:
    settings = get_settings()
    detail = reason if settings.debug else AUTH_FAILED_MESSAGE
    logger.warning("google verify failed | %s", reason)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def verify_google_id_token(id_token: str) -> Dict[str, Any]:
    settings = get_settings()
    preview = jwt_payload_preview(id_token)
    logger.info(
        "google verify start | expected_aud=%s jwt_preview=%s",
        settings.google_ios_client_id,
        preview,
    )

    try:
        signing_key = _get_jwks_client().get_signing_key_from_jwt(id_token)
        claims = jwt.decode(
            id_token,
            signing_key.key,
            algorithms=["RS256"],
            audience=settings.google_ios_client_id,
            issuer=list(GOOGLE_ISSUERS),
            options={"require": ["exp", "sub", "iss", "aud"]},
        )
    except PyJWTError as error:
        _raise_auth_failed(f"Google token invalid: {type(error).__name__}: {error}")

    email_verified = claims.get("email_verified")
    if email_verified is not None and email_verified not in (True, "true"):
        _raise_auth_failed(f"Google email not verified: {email_verified}")

    logger.info("google verify success | sub=%s aud=%s", claims.get("sub"), claims.get("aud"))
    return claims
