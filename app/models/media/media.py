from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character_media import CharacterMedia
    from app.models.chatting.chatting_media import ChattingMedia
    from app.models.media.file_store import FileStore
    from app.models.gallery.gallery_media import GalleryMedia
    from app.models.post.post_media import PostMedia


class Media(Base):
    __tablename__ = "media"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    media_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[Optional[str]] = mapped_column(String(50))

    file_stores: Mapped[list["FileStore"]] = relationship(
        back_populates="media",
        cascade="all, delete-orphan",
    )
    character_media_links: Mapped[list["CharacterMedia"]] = relationship(
        back_populates="media",
    )
    post_media_links: Mapped[list["PostMedia"]] = relationship(
        back_populates="media",
    )
    gallery_media_links: Mapped[list["GalleryMedia"]] = relationship(
        back_populates="media",
    )
    chatting_media_links: Mapped[list["ChattingMedia"]] = relationship(
        back_populates="media",
    )
