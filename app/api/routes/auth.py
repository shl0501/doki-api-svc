import hashlib
import logging

from fastapi import APIRouter, HTTPException, status

from app.api.schemas.auth import AppleAuthRequest, GoogleAuthRequest, GoogleAuthResponse, MemberResponse
from app.services.auth import (
    AUTH_FAILED_MESSAGE,
    create_access_token,
    jwt_payload_preview,
    log_claims,
    token_fingerprint,
    verify_apple_id_token,
    verify_google_id_token,
)

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
logger = logging.getLogger("dokilabs.auth")


def _member_id_from_provider_sub(provider_sub: str) -> int:
    digest = hashlib.sha256(provider_sub.encode()).digest()
    return int.from_bytes(digest[:4], "big") or 1


@router.post("/apple", response_model=GoogleAuthResponse)
async def apple_auth(body: AppleAuthRequest):
    logger.info(
        "POST /apple start | %s | jwt_preview=%s",
        token_fingerprint(body.id_token),
        jwt_payload_preview(body.id_token),
    )
    logger.info("POST /apple note: auth endpoint does NOT use database (stateless token exchange)")

    try:
        claims = await verify_apple_id_token(body.id_token)
    except HTTPException as error:
        logger.warning("POST /apple verify failed | status=%s detail=%s", error.status_code, error.detail)
        raise

    apple_sub = claims.get("sub")
    if not apple_sub:
        logger.warning("POST /apple missing sub claim")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=AUTH_FAILED_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        )

    member_id = _member_id_from_provider_sub(f"apple:{apple_sub}")
    log_claims("apple", claims)
    logger.info("POST /apple success | member_id=%s is_new_user=true", member_id)

    return GoogleAuthResponse(
        access_token=create_access_token(member_id),
        is_new_user=True,
        member=MemberResponse(
            id=member_id,
            email=claims.get("email"),
            nickname=None,
        ),
    )


@router.post("/google", response_model=GoogleAuthResponse)
async def google_auth(body: GoogleAuthRequest):
    logger.info(
        "POST /google start | %s | jwt_preview=%s",
        token_fingerprint(body.id_token),
        jwt_payload_preview(body.id_token),
    )
    logger.info("POST /google note: auth endpoint does NOT use database (stateless token exchange)")

    try:
        claims = await verify_google_id_token(body.id_token)
    except HTTPException as error:
        logger.warning("POST /google verify failed | status=%s detail=%s", error.status_code, error.detail)
        raise

    google_sub = claims.get("sub")
    if not google_sub:
        logger.warning("POST /google missing sub claim")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=AUTH_FAILED_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        )

    member_id = _member_id_from_provider_sub(google_sub)
    log_claims("google", claims)
    logger.info("POST /google success | member_id=%s is_new_user=true", member_id)

    return GoogleAuthResponse(
        access_token=create_access_token(member_id),
        is_new_user=True,
        member=MemberResponse(
            id=member_id,
            email=claims.get("email"),
            nickname=claims.get("name"),
        ),
    )
