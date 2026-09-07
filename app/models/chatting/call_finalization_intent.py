from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import BigInteger, DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CallFinalizationIntent(Base):
    __tablename__ = "call_finalization_intent"
    call_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("video_chatting.id", ondelete="CASCADE"),
        primary_key=True,
    )
    run_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("chat_run_finalization.run_id"), unique=True
    )
    end_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    call_end_history_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("chatting_history.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
