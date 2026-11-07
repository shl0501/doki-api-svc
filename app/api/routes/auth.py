import logging

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas.auth import (
    AppleAuthRequest,
    GoogleAuthRequest,
    GoogleAuthResponse,
    GuestRequest,
    KakaoAuthRequest,
    KakaoCodeAuthRequest,
    MemberResponse,
    RefreshRequest,
)
from app.api.deps import get_clients
from app.clients import ExternalClients
from app.db.session import get_db
from app.models.member.member import Member
from app.services.auth.errors import AuthFailed
from app.services.auth import (
    create_access_token,
    exchange_kakao_authorization_code,
    issue_session,
    rotate_session,
    verify_apple_id_token,
    verify_google_id_token,
    verify_kakao_access_token,
)
from app.services.credit.signup_bonus import grant_signup_bonus
from app.services.member import get_or_create_social_member

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
logger = logging.getLogger("dokilabs.auth")


async def _login(db, *, social_type, claims) -> GoogleAuthResponse:
    sub = claims.get("sub")
    if not sub:
        raise AuthFailed()
    member, is_new = await get_or_create_social_member(
        db,
        social_type=social_type,
        social_id=sub,
        email=claims.get("email"),
        nickname=claims.get("name"),
    )
    if is_new:
        # 가입 보너스는 회원 행과 한 커밋이다 — 회원만 남고 보너스가 빠지는 일이 없다.
        await grant_signup_bonus(db, member_id=member.id)
    access = create_access_token(member.id)
    refresh = await issue_session(db, member_id=member.id)
    await db.commit()
    logger.info("login success | provider=%s member_id=%s is_new=%s", social_type, member.id, is_new)
    return GoogleAuthResponse(
        access_token=access,
        refresh_token=refresh,
        is_new_user=is_new,
        member=MemberResponse(
            id=member.id,
            email=member.email,
            nickname=member.nickname,
            birth_date=member.birth_date.isoformat() if member.birth_date else None,
            gender=member.gender,
        ),
    )


@router.post("/apple", response_model=GoogleAuthResponse)
async def apple_auth(
    body: AppleAuthRequest,
    db: AsyncSession = Depends(get_db),
    clients: ExternalClients = Depends(get_clients),
):
    claims = await verify_apple_id_token(body.id_token, clients.apple_jwks)
    return await _login(db, social_type="apple", claims=claims)


@router.post("/google", response_model=GoogleAuthResponse)
async def google_auth(
    body: GoogleAuthRequest,
    db: AsyncSession = Depends(get_db),
    clients: ExternalClients = Depends(get_clients),
):
    claims = await verify_google_id_token(body.id_token, clients.google_jwks)
    return await _login(db, social_type="google", claims=claims)


@router.post("/kakao", response_model=GoogleAuthResponse)
async def kakao_auth(
    body: KakaoAuthRequest,
    db: AsyncSession = Depends(get_db),
    clients: ExternalClients = Depends(get_clients),
):
    claims = await verify_kakao_access_token(body.access_token, clients.kakao_http)
    return await _login(db, social_type="kakao", claims=claims)


@router.post("/kakao/code", response_model=GoogleAuthResponse)
async def kakao_code_auth(
    body: KakaoCodeAuthRequest,
    db: AsyncSession = Depends(get_db),
    clients: ExternalClients = Depends(get_clients),
):
    access_token = await exchange_kakao_authorization_code(
        body.code, body.redirect_uri, clients.kakao_http
    )
    claims = await verify_kakao_access_token(access_token, clients.kakao_http)
    return await _login(db, social_type="kakao", claims=claims)


@router.post("/refresh", response_model=GoogleAuthResponse)
async def refresh(body: RefreshRequest, db: AsyncSession = Depends(get_db)):
    member_id, new_refresh = await rotate_session(db, body.refresh_token)
    member = await db.get(Member, member_id)
    access = create_access_token(member_id)
    await db.commit()
    return GoogleAuthResponse(
        access_token=access,
        refresh_token=new_refresh,
        is_new_user=False,
        member=MemberResponse(
            id=member_id,
            email=member.email,
            nickname=member.nickname,
            birth_date=member.birth_date.isoformat() if member.birth_date else None,
            gender=member.gender,
        ),
    )


@router.post("/guest", response_model=GoogleAuthResponse)
async def guest(body: GuestRequest, db: AsyncSession = Depends(get_db)):
    """게스트 세션 발급. body.device_id는 향후 기기 dedup용으로 예약된 필드이며 현재는 사용하지 않는다."""
    member = Member(status="guest")
    db.add(member)
    await db.flush()
    access = create_access_token(member.id)
    refresh = await issue_session(db, member_id=member.id)
    await db.commit()
    return GoogleAuthResponse(
        access_token=access,
        refresh_token=refresh,
        is_new_user=True,
        member=MemberResponse(id=member.id, email=None, nickname=None, birth_date=None, gender=None),
    )
