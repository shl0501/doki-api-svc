from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.member.member import Member


class AuthSession(Base):
    """리프레시 토큰 세션. 토큰은 해시만 저장한다. 게스트 세션도 동일 테이블."""

    __tablename__ = "auth_session"

    # sqlite에서는 선언 타입이 정확히 "INTEGER"여야 rowid alias로 자동증가한다
    # (BIGINT는 해당 안 됨). 운영 DB(Postgres 등)는 BigInteger 그대로 유지.
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True
    )
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    refresh_token_hash: Mapped[str] = mapped_column(
        String(255), nullable=False, unique=True, index=True
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    member: Mapped["Member"] = relationship(back_populates="auth_sessions")
