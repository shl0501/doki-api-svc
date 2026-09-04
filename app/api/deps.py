from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.session import get_db
from app.models.member.member import Member
from app.services.auth import decode_access_token

security = HTTPBearer(auto_error=False)

MISSING_MEMBER_MESSAGE = "회원 정보를 찾을 수 없습니다. 다시 로그인해 주세요."


def unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def decode_member_id(credentials: HTTPAuthorizationCredentials | None) -> int:
    """Bearer 토큰에서 회원 id 를 꺼낸다. 없거나 깨졌으면 401."""
    if credentials is None:
        raise unauthorized("로그인이 필요합니다.")
    payload = decode_access_token(credentials.credentials)
    return int(payload["sub"])


async def member_exists(db: AsyncSession, member_id: int) -> bool:
    """access token 은 서명만 검증하는 JWT 라 회원 행이 사라진 뒤(탈퇴·삭제·DB 리셋)에도
    만료 전까지 통과한다. 그대로 두면 쓰기 요청이 member FK 위반으로 500 이 나고,
    클라이언트는 401 이 아니라서 재로그인 경로를 타지 못한다. 행 존재를 여기서 확인한다."""
    return await db.scalar(select(Member.id).where(Member.id == member_id)) is not None


async def get_optional_member_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> int | None:
    if credentials is None:
        return None
    # optional 인증: 토큰이 만료·손상됐거나 회원이 사라졌으면 401을 던지지 않고 익명(None)으로
    # 강등한다. (공개 목록 엔드포인트를 stale 토큰 보유 클라이언트도 익명으로 열람 가능)
    try:
        member_id = decode_member_id(credentials)
    except HTTPException:
        return None
    if not await member_exists(db, member_id):
        return None
    return member_id


async def get_required_member_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> int:
    """일반 라우트용. 라우트와 같은 요청 세션(get_db)으로 회원 존재를 확인한다.

    SSE 스트림 라우트는 이걸 쓰지 않는다 — 요청 세션이 스트림 내내 커넥션을 잡기 때문이다.
    그쪽은 conversation_stream.get_stream_member_id 가 짧은 세션으로 같은 검사를 한다.
    """
    member_id = decode_member_id(credentials)
    if not await member_exists(db, member_id):
        raise unauthorized(MISSING_MEMBER_MESSAGE)
    return member_id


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
        raise unauthorized("로그인이 필요합니다.")
    member = await db.scalar(select(Member).where(Member.email == DEV_MEMBER_EMAIL))
    if member is None:
        member = Member(nickname="dev-tester", status="active", email=DEV_MEMBER_EMAIL)
        db.add(member)
        await db.flush()
    return member.id
