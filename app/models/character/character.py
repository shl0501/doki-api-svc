from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_follow import CharacterFollow
    from app.models.character.character_media import CharacterMedia
    from app.models.chatting.chatting_room import ChattingRoom
    from app.models.gallery.gallery import Gallery
    from app.models.member.member_character import MemberCharacter
    from app.models.shorts.shorts import Shorts
    from app.models.video.video_chatting import VideoChatting
    from app.models.video.character_video import CharacterVideo
    from app.models.character.character_swipe import CharacterSwipe
    from app.models.media.voice import Voice


class Character(Base):
    __tablename__ = "character"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    voice_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("voice.id"),
        nullable=False,
        index=True,
    )
    name: Mapped[Optional[str]] = mapped_column(String(255))
    handle: Mapped[Optional[str]] = mapped_column(String(100), unique=True)
    total_follower: Mapped[Optional[int]] = mapped_column(Integer)
    introduce: Mapped[Optional[str]] = mapped_column(Text)
    is_online: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )

    voice: Mapped["Voice"] = relationship(back_populates="characters")
    media_links: Mapped[list["CharacterMedia"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    galleries: Mapped[list["Gallery"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    followers: Mapped[list["CharacterFollow"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    member_characters: Mapped[list["MemberCharacter"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    chatting_rooms: Mapped[list["ChattingRoom"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    video_chattings: Mapped[list["VideoChatting"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    shorts: Mapped[list["Shorts"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    videos: Mapped[list["CharacterVideo"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
    swipes: Mapped[list["CharacterSwipe"]] = relationship(
        back_populates="character",
        cascade="all, delete-orphan",
    )
