from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base
from app.services.chat_stream.types import StreamTurnStatus


class ChatStreamTurn(Base):
    __tablename__ = "chat_stream_turn"
    __table_args__ = (
        UniqueConstraint(
            "member_id",
            "client_message_id",
            name="uq_chat_stream_turn_member_client_message",
        ),
        CheckConstraint(
            "status IN ('pending','streaming','completed','failed')",
            name="ck_chat_stream_turn_status",
        ),
        Index("ix_chat_stream_turn_status", "status"),
        Index(
            "ix_chat_stream_turn_member_character_created",
            "member_id",
            "character_id",
            "created_at",
        ),
    )

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        nullable=False,
    )
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
    )
    character_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("character.id", ondelete="CASCADE"),
        nullable=False,
    )
    chatting_room_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("chatting_room.id", ondelete="CASCADE"),
        nullable=False,
    )
    client_message_id: Mapped[str] = mapped_column(String(128), nullable=False)
    user_message: Mapped[str] = mapped_column(Text, nullable=False)
    chat_svc_run_id: Mapped[str | None] = mapped_column(String(128))
    generation_job_id: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[StreamTurnStatus] = mapped_column(
        String(24),
        nullable=False,
        default=StreamTurnStatus.PENDING,
        server_default=StreamTurnStatus.PENDING.value,
    )
    last_event_id: Mapped[int] = mapped_column(
        BigInteger,
        nullable=False,
        default=0,
        server_default="0",
    )
    terminal_event_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
        onupdate=func.now(),
        nullable=False,
    )
