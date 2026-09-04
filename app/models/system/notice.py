from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Notice(Base):
    """공지사항. 운영이 DB 에 행을 넣으면 앱 업데이트 없이 바로 뜬다."""

    __tablename__ = "notice"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    #: 위에 고정할 공지(점검·중요 안내). 목록에서 먼저 나온다.
    is_pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    #: 초안 상태로 미리 넣어 두고 때가 되면 켠다.
    published: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
