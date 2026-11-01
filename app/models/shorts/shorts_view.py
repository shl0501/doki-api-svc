from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ShortsView(Base):
    """회원이 쇼츠를 펼쳐 본 기록. 회원·편마다 한 행이고, 다시 보면 `last_seen_at` 만 고친다.

    앱 전체 피드를 "안 본 편 먼저, 본 편은 맨 아래"로 줄 세울 때 쓴다
    (`services.shorts.feed_rank`). 몇 번 봤는지는 세지 않는다 — 순서에 필요한 건 봤는지와 언제인지뿐이다.
    """

    __tablename__ = "shorts_view"

    member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("member.id", ondelete="CASCADE"), primary_key=True
    )
    shorts_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("shorts.id", ondelete="CASCADE"), primary_key=True
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
