from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, Boolean, ForeignKey, Integer, String, Text
from sqlalchemy import text as sa_text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_media import CharacterMedia
    from app.models.chatting.chatting_media import ChattingMedia
    from app.models.media.file_store import FileStore
    from app.models.media.media_tag import MediaTag
    from app.models.gallery.gallery_media import GalleryMedia
    from app.models.shorts.shorts import Shorts
    from app.models.character.character_video import CharacterVideo
    from app.models.character.character_action import CharacterAction
    from app.models.character.character_clip import CharacterClip
    from app.models.character.character_photo import CharacterPhoto


class Media(Base):
    __tablename__ = "media"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    media_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[Optional[str]] = mapped_column(String(50))
    #: 앱(iOS·AND)에는 보내지 않는 파일(스토어 심사 정책). 웹은 그대로 받는다.
    #: 같은 파일이 단계 사진·만남 전 이야기·갤러리·숏츠·행동 어디에 걸려 있어도 이 표시 하나로
    #: 앱 응답에서 빠진다(content_access.app_hidden_media_ids). 값은 배포 잡
    #: scripts.set_audience_flags 의 APP_HIDDEN_MEDIA 목록이 맞춘다 — 앱 재심사 없이 바꾼다.
    #:
    #: 기본값은 DB(server_default)만 채운다 — 파이썬 기본값을 두면 모든 INSERT 에 이 컬럼이 실려
    #: 137 이전 스키마에서 도는 배포 잡·마이그레이션 테스트가 깨진다. 같은 이유로 지연 로딩한다:
    #: Media 행을 읽을 때 이 컬럼을 SELECT 에 싣지 않고, 쓰는 곳은 컬럼을 직접 고른다.
    app_hidden: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=sa_text("false"), deferred=True
    )

    file_stores: Mapped[list["FileStore"]] = relationship(
        back_populates="media",
        cascade="all, delete-orphan",
    )
    character_media_links: Mapped[list["CharacterMedia"]] = relationship(
        back_populates="media",
    )
    gallery_media_links: Mapped[list["GalleryMedia"]] = relationship(
        back_populates="media",
    )
    chatting_media_links: Mapped[list["ChattingMedia"]] = relationship(
        back_populates="media",
    )
    shorts_links: Mapped[list["Shorts"]] = relationship(
        back_populates="media",
    )
    character_videos: Mapped[list["CharacterVideo"]] = relationship(
        back_populates="media",
    )
    tag_links: Mapped[list["MediaTag"]] = relationship(
        back_populates="media",
        cascade="all, delete-orphan",
    )
    character_actions: Mapped[list["CharacterAction"]] = relationship(
        back_populates="media",
    )
    character_clips: Mapped[list["CharacterClip"]] = relationship(
        back_populates="media",
    )
    character_photos: Mapped[list["CharacterPhoto"]] = relationship(
        back_populates="media",
    )
