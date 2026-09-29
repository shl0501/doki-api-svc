from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException, status
from jwt import PyJWTError

from app.config import get_settings

AUTH_FAILED_MESSAGE = "Authentication failed"


def create_access_token(member_id: int) -> str:
    settings = get_settings()
    issued_at = datetime.now(timezone.utc)
    expires_at = issued_at + timedelta(minutes=settings.jwt_expire_minutes)

    payload = {
        "sub": str(member_id),
        "iss": settings.jwt_issuer,
        "iat": issued_at,
        "exp": expires_at,
        "type": "access",
    }

    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def decode_access_token(token: str) -> dict:
    settings = get_settings()

    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "sub", "iat", "iss", "type"]},
        )
    except PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=AUTH_FAILED_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if payload.get("type") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=AUTH_FAILED_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        )

    return payload
