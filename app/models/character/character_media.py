from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.media.media import Media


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
