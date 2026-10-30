import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.member.auth_session import AuthSession


def generate_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def issue_session(db: AsyncSession, *, member_id: int) -> str:
    raw = generate_refresh_token()
    db.add(
        AuthSession(
            member_id=member_id,
            refresh_token_hash=hash_refresh_token(raw),
            expires_at=datetime.now(timezone.utc) + timedelta(days=get_settings().jwt_refresh_ttl_days),
        )
    )
    await db.flush()
    return raw


async def rotate_session(db: AsyncSession, raw_token: str) -> tuple[int, str]:
    """리프레시 토큰을 한 번만 새 토큰으로 바꾼다.

    찾기와 지우기를 한 문장으로 한다. 같은 토큰으로 두 요청이 겹치면 뒤 요청은 앞 요청의
    행 잠금을 기다렸다가 지울 행이 없어 401 이 된다(순차 재사용과 같은 응답).
    """
    row = (
        await db.execute(
            delete(AuthSession)
            .where(AuthSession.refresh_token_hash == hash_refresh_token(raw_token))
            .returning(AuthSession.member_id, AuthSession.expires_at)
        )
    ).first()
    expires_at = row.expires_at if row else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if row is None or expires_at < datetime.now(timezone.utc):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="리프레시 토큰이 유효하지 않습니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    new_raw = await issue_session(db, member_id=row.member_id)
    return row.member_id, new_raw
