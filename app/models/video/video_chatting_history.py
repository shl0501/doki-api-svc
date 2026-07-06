from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.video.video_chatting import VideoChatting


class VideoChattingHistory(Base):
    __tablename__ = "video_chatting_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    video_chatting_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("vedio_chatting.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    content: Mapped[Optional[str]] = mapped_column(Text)
    sender_type: Mapped[Optional[str]] = mapped_column(String(50))

    video_chatting: Mapped["VideoChatting"] = relationship(back_populates="histories")
