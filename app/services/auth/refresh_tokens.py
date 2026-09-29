import hashlib
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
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
    session = await db.scalar(
        select(AuthSession).where(AuthSession.refresh_token_hash == hash_refresh_token(raw_token))
    )
    expires_at = session.expires_at if session else None
    if expires_at is not None and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if session is None or expires_at < datetime.now(timezone.utc):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="리프레시 토큰이 유효하지 않습니다.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    member_id = session.member_id
    await db.delete(session)
    await db.flush()
    new_raw = await issue_session(db, member_id=member_id)
    return member_id, new_raw
