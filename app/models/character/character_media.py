from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.media.media import Media


class ProfileUsage:
    """character_media.usage_type 표준 값(프로필 슬롯 구분).

    프로필은 여러 개일 수 있고, 탐색(스와이프) 화면에서 재생되는 영상과 단순 사진의
    성격이 달라 usage_type 값으로 구분한다. media.media_type(image/video)과 함께 검증한다.
    """

    EXPLORE_VIDEO = "explore_video"  # 탐색(스와이프)용 프로필 영상 → media_type='video'
    PROFILE_PHOTO = "profile_photo"  # 기본 프로필 사진 → media_type='image'

    ALL = frozenset({EXPLORE_VIDEO, PROFILE_PHOTO})


class CharacterMedia(Base):
    __tablename__ = "character_media"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    media_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("media.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    usage_type: Mapped[str] = mapped_column(String(100), nullable=False)
    content_order: Mapped[Optional[int]] = mapped_column(Integer)

    character: Mapped["Character"] = relationship(back_populates="media_links")
    media: Mapped["Media"] = relationship(back_populates="character_media_links")
