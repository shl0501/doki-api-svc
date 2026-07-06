from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.chatting.chatting_media import ChattingMedia
    from app.models.chatting.chatting_room import ChattingRoom


class ChattingHistory(Base):
    __tablename__ = "chatting_history"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    chatting_room_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("chatting_room.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    content: Mapped[Optional[str]] = mapped_column(Text)
    sender_type: Mapped[Optional[str]] = mapped_column(String(50))
    message_type: Mapped[Optional[str]] = mapped_column(String(50))

    chatting_room: Mapped["ChattingRoom"] = relationship(
        back_populates="histories",
        foreign_keys=[chatting_room_id],
    )
    media_links: Mapped[list["ChattingMedia"]] = relationship(
        back_populates="chatting_history",
        cascade="all, delete-orphan",
    )
