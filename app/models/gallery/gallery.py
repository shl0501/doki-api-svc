from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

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

    character: Mapped["Character"] = relationship(back_populates="galleries")
    media_links: Mapped[list["GalleryMedia"]] = relationship(
        back_populates="gallery",
        cascade="all, delete-orphan",
    )
    likes: Mapped[list["GalleryLike"]] = relationship(
        back_populates="gallery",
        cascade="all, delete-orphan",
    )
