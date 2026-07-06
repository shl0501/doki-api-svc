from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.chatting.chatting_room import ChattingRoom
    from app.models.member.member import Member
    from app.models.video.video_chatting import VideoChatting


class MemberCharacter(Base):
    __tablename__ = "member_character"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    character: Mapped["Character"] = relationship(back_populates="member_characters")
    member: Mapped["Member"] = relationship(back_populates="member_characters")
    chatting_rooms: Mapped[list["ChattingRoom"]] = relationship(
        back_populates="member_character",
        cascade="all, delete-orphan",
    )
    video_chattings: Mapped[list["VideoChatting"]] = relationship(
        back_populates="member_character",
        cascade="all, delete-orphan",
    )
