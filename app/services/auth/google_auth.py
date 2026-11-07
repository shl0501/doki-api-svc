from typing import Any, Dict

import jwt
from jwt import PyJWKClient, PyJWTError

from app.config import get_settings
from app.services.auth.auth_logging import logger
from app.services.auth.errors import AUTH_FAILED_MESSAGE, AuthFailed

GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")


def _raise_auth_failed(reason: str) -> None:
    settings = get_settings()
    detail = reason if settings.debug else AUTH_FAILED_MESSAGE
    logger.warning("google verify failed | %s", reason)
    raise AuthFailed(detail)


async def verify_google_id_token(id_token: str, jwks: PyJWKClient) -> Dict[str, Any]:
    """`jwks` 는 진입점이 만든 구글 키 클라이언트다(ADR-0035 X3, `app/clients.py`)."""
    settings = get_settings()
    logger.info("google verify start")

    try:
        signing_key = jwks.get_signing_key_from_jwt(id_token)
        expected_audiences = list(settings.google_audiences)
        if not expected_audiences:
            _raise_auth_failed("Google audience configuration missing")

        claims = jwt.decode(
            id_token,
            signing_key.key,
            algorithms=["RS256"],
            audience=expected_audiences,
            issuer=list(GOOGLE_ISSUERS),
            leeway=settings.jwt_clock_skew_seconds,
            options={"require": ["exp", "sub", "iss", "aud"]},
        )
    except PyJWTError as error:
        _raise_auth_failed(f"Google token invalid: {type(error).__name__}: {error}")

    email_verified = claims.get("email_verified")
    if email_verified is not None and email_verified not in (True, "true"):
        _raise_auth_failed(f"Google email not verified: {email_verified}")

    logger.info("google verify success")
    return claims
