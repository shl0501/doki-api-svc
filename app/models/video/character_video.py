from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.character.character import Character
    from app.models.media.media import Media
    from app.models.video.character_video_trigger import CharacterVideoTrigger


class CharacterVideo(Base):
    """캐릭터가 대화·통화에서 재생하는 AI 선택용 영상 카탈로그.

    실제 파일은 media/file_store가 담당하고, 이 테이블은 AI가 어떤 영상을 고를지
    판단하는 데 필요한 메타데이터(context·trigger·description·emotion·intent)만 가진다.
    context: 'call' | 'reaction' | 'chat'
    """

    __tablename__ = "character_video"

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
    context: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    emotion: Mapped[Optional[str]] = mapped_column(String(50))
    intent: Mapped[Optional[str]] = mapped_column(String(50))
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    character: Mapped["Character"] = relationship(back_populates="videos")
    media: Mapped["Media"] = relationship(back_populates="character_videos")
    triggers: Mapped[list["CharacterVideoTrigger"]] = relationship(
        back_populates="character_video",
        cascade="all, delete-orphan",
    )
