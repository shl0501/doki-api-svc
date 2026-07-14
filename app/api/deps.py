from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_db
from app.models.member.member import Member
from app.services.auth import decode_access_token, decode_admin_token

security = HTTPBearer(auto_error=False)


def get_optional_member_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> int | None:
    if credentials is None:
        return None
    # optional 인증: 토큰이 만료·손상됐으면 401을 던지지 않고 익명(None)으로 강등한다.
    # (공개 목록 엔드포인트를 stale 토큰 보유 클라이언트도 익명으로 열람 가능)
    try:
        payload = decode_access_token(credentials.credentials)
    except HTTPException:
        return None
    return int(payload["sub"])


def get_required_member_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> int:
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="로그인이 필요합니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_access_token(credentials.credentials)
    return int(payload["sub"])


DEV_MEMBER_EMAIL = "dev@dokilabs.local"


async def get_member_id_allow_dev(
    member_id: int | None = Depends(get_optional_member_id),
    db: AsyncSession = Depends(get_db),
) -> int:
    """토큰이 있으면 그 멤버, 없으면 DEBUG 한정 dev 멤버 폴백 (스펙 D8 — 로그인 스킵).

    로그인 연동 시 클라이언트가 Authorization 헤더만 실으면 서버 변경 없음.
    """
    if member_id is not None:
        return member_id
    if not get_settings().debug:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="로그인이 필요합니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    member = await db.scalar(select(Member).where(Member.email == DEV_MEMBER_EMAIL))
    if member is None:
        member = Member(nickname="dev-tester", status="active", email=DEV_MEMBER_EMAIL)
        db.add(member)
        await db.flush()
    return member.id


def require_admin(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
) -> None:
    """관리자 전용 엔드포인트 게이트. 관리자 토큰(type=admin)만 통과."""
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="관리자 인증이 필요합니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    decode_admin_token(credentials.credentials)
