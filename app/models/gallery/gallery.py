from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, true
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base
from app.models.media.access_tier import ContentAccessTier

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.gallery.gallery_like import GalleryLike
    from app.models.gallery.gallery_media import GalleryMedia


class Gallery(Base):
    __tablename__ = "gallery"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: 유료 표시. 게시글 단위다 — 한 게시글 안의 사진 몇 장만 유료로 두지 않는다.
    #: 그리드에서 잠금을 보여 주는 자리가 게시글 한 칸이라, 장 단위로 나누면 칸 하나에
    #: 유료·무료가 섞여 무엇을 그려야 할지 정할 수 없다. 장 단위가 필요해지면
    #: `gallery_media` 에 같은 컬럼을 더한다.
    #:
    #: 쇼츠와 마찬가지로 **표시**까지다. 해금 기록은 아직 없고, 원본 URL 은 그대로
    #: 나간다.
    access_tier: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=ContentAccessTier.DEFAULT,
        server_default=ContentAccessTier.DEFAULT,
    )
    #: 이 게시글의 이용 등급. 캐릭터 등급과 별개다 — 전체 이용가 캐릭터에도 성인용
    #: 게시글이 있을 수 있다. ADULT 는 웹 + 인증 성인에게만 나간다(content_access).
    #: 유료(access_tier)와 마찬가지로 게시글 단위다.
    audience_rating: Mapped[str] = mapped_column(
        String(10), nullable=False, server_default="ALL", default="ALL"
    )
    #: 내렸는가. 같은 미디어의 숏츠와 함께 내리고 올린다(운영 API). 지우지 않는다.
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=true()
    )
    #: 해금에 드는 크레딧. free 면 NULL.
    unlock_cost: Mapped[Optional[int]] = mapped_column(Integer)
    caption: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    character: Mapped["Character"] = relationship(back_populates="galleries")
    media_links: Mapped[list["GalleryMedia"]] = relationship(
        back_populates="gallery",
        cascade="all, delete-orphan",
    )
    likes: Mapped[list["GalleryLike"]] = relationship(
        back_populates="gallery",
        cascade="all, delete-orphan",
    )
