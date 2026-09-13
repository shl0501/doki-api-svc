from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON, Uuid

from app.db.base import Base


class CallFinalizationIntent(Base):
    __tablename__ = "call_finalization_intent"
    __table_args__ = (
        CheckConstraint(
            "session_attempt_count >= 0 AND session_failure_count >= 0",
            name="ck_call_session_counters",
        ),
        CheckConstraint(
            "(session_idempotency_key IS NULL) = (session_request IS NULL)",
            name="ck_call_session_request",
        ),
        CheckConstraint(
            "session_requested_at IS NULL OR session_request IS NOT NULL",
            name="ck_call_session_requested",
        ),
        CheckConstraint(
            "(session_claim_token IS NULL) = (session_claim_until IS NULL)",
            name="ck_call_session_lease",
        ),
        CheckConstraint(
            "session_claim_token IS NULL OR session_requested_at IS NOT NULL",
            name="ck_call_session_claim_request",
        ),
        CheckConstraint(
            "end_reason IS NULL OR end_reason IN ('USER_END','ABANDONED_REENTRY')",
            name="ck_call_end_reason",
        ),
        Index("ix_call_session_due", "session_available_at", "call_id"),
    )
    session_idempotency_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    session_request: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB, "postgresql")
    )
    session_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    session_available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    session_claim_token: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    session_claim_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    session_attempt_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    session_failure_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    session_last_error_code: Mapped[str | None] = mapped_column(String(64))
    end_reason: Mapped[str | None] = mapped_column(String(32))
    call_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("video_chatting.id", ondelete="CASCADE"),
        primary_key=True,
    )
    run_id: Mapped[str | None] = mapped_column(
        String(128), ForeignKey("chat_run_finalization.run_id"), unique=True
    )
    end_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    call_end_history_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("chatting_history.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
