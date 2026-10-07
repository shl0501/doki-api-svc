from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.base import Base


class StreamTurnStatus(StrEnum):
    PENDING = "pending"
    STREAMING = "streaming"
    COMPLETED = "completed"
    FAILED = "failed"


class GenerationExecutionMode(StrEnum):
    WORKER = "worker"
    INLINE = "inline"


class StreamOperationKind(StrEnum):
    MESSAGE = "message"
    OPENING = "opening"


class ChatStreamTurn(Base):
    __tablename__ = "chat_stream_turn"
    __table_args__ = (
        CheckConstraint("recovery_owner_version IS NULL OR recovery_owner_version = 1", name="ck_chat_turn_recovery_owner"),
        UniqueConstraint(
            "member_id",
            "client_message_id",
            name="uq_chat_stream_turn_member_client_message",
        ),
        CheckConstraint(
            "reconcile_miss_count >= 0",
            name="ck_chat_stream_turn_reconcile_misses",
        ),
        CheckConstraint(
            "(reconcile_claim_token IS NULL) = (reconcile_lease_until IS NULL)",
            name="ck_chat_stream_turn_reconcile_lease",
        ),
        Index(
            "ix_chat_stream_turn_pair_unfinished",
            "member_id",
            "character_id",
            postgresql_where=text("status IN ('pending','streaming')"),
            sqlite_where=text("status IN ('pending','streaming')"),
        ),
        Index(
            "ix_chat_stream_turn_owned_due", "reconcile_available_at", "id",
            postgresql_where=text("recovery_owner_version = 1 AND reconcile_quarantined_at IS NULL AND (status IN ('pending','streaming') OR (status = 'completed' AND committed_turn_no IS NULL))"),
            sqlite_where=text("recovery_owner_version = 1 AND reconcile_quarantined_at IS NULL AND (status IN ('pending','streaming') OR (status = 'completed' AND committed_turn_no IS NULL))"),
        ),
        Index(
            "ix_chat_stream_turn_marker_due", "reconcile_available_at", "id",
            postgresql_where=text("reconcile_quarantined_at IS NULL AND status = 'completed' AND committed_turn_no IS NULL"),
            sqlite_where=text("reconcile_quarantined_at IS NULL AND status = 'completed' AND committed_turn_no IS NULL"),
        ),
        Index(
            "ix_chat_stream_turn_recovery_due", "reconcile_available_at", "id",
            postgresql_where=text("reconcile_quarantined_at IS NULL AND status IN ('pending','streaming') AND chat_svc_run_id IS NOT NULL"),
            sqlite_where=text("reconcile_quarantined_at IS NULL AND status IN ('pending','streaming') AND chat_svc_run_id IS NOT NULL"),
        ),
        Index(
            "ix_chat_stream_turn_pair_due",
            "member_id",
            "character_id",
            "status",
            "reconcile_available_at",
            "id",
        ),
        Index(
            "ix_chat_stream_turn_run_due",
            "chat_svc_run_id",
            "status",
            "reconcile_available_at",
            "id",
        ),
        CheckConstraint(
            "status IN ('pending','streaming','completed','failed')",
            name="ck_chat_stream_turn_status",
        ),
        CheckConstraint(
            "generation_attempt >= 0",
            name="ck_chat_stream_turn_generation_attempt",
        ),
        CheckConstraint(
            "execution_mode IS NULL OR execution_mode IN ('worker','inline')",
            name="ck_chat_stream_turn_execution_mode",
        ),
        CheckConstraint(
            "(failure_code IS NULL AND failure_retryable IS NULL) OR "
            "(failure_code IS NOT NULL AND failure_retryable IS NOT NULL)",
            name="ck_chat_stream_turn_failure_pair",
        ),
        CheckConstraint(
            "operation_kind IN ('message','opening')",
            name="ck_chat_stream_turn_operation_kind",
        ),
        Index("ix_chat_stream_turn_status", "status"),
        Index("ix_chat_stream_turn_run_committed", "chat_svc_run_id", "committed_turn_no"),
        Index(
            "ix_chat_stream_turn_unfinished_mode",
            "execution_mode",
            "status",
            "created_at",
            "id",
        ),
        Index(
            "ix_chat_stream_turn_run_operation_status",
            "chat_svc_run_id",
            "operation_kind",
            "status",
        ),
        Index(
            "ix_chat_stream_turn_member_character_created",
            "member_id",
            "character_id",
            "created_at",
        ),
        # 웹 통화 답장의 하루 상한이 "이 회원의 오늘 턴"을 센다(마이그레이션 124).
        Index("ix_chat_stream_turn_member_created", "member_id", "created_at"),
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
    video_chatting_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("video_chatting.id", ondelete="SET NULL"), index=True
    )
    client_message_id: Mapped[str] = mapped_column(String(128), nullable=False)
    # New turns keep an empty placeholder plus a verifier. Legacy rows retain their
    # plaintext and a NULL verifier for rollout-compatible idempotency comparison.
    user_message: Mapped[str] = mapped_column(Text, nullable=False)
    user_message_fingerprint: Mapped[str | None] = mapped_column(String(64))
    operation_kind: Mapped[StreamOperationKind] = mapped_column(
        String(16),
        nullable=False,
        default=StreamOperationKind.MESSAGE,
        server_default=StreamOperationKind.MESSAGE,
    )
    chat_svc_run_id: Mapped[str | None] = mapped_column(String(128))
    generation_job_id: Mapped[str | None] = mapped_column(String(128))
    generation_attempt: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    execution_mode: Mapped[GenerationExecutionMode | None] = mapped_column(String(16))
    failure_code: Mapped[str | None] = mapped_column(String(64))
    failure_retryable: Mapped[bool | None] = mapped_column(Boolean)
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
    committed_turn_no: Mapped[int | None] = mapped_column(BigInteger)
    recovery_owner_version: Mapped[int | None] = mapped_column(Integer)
    reconcile_error_code: Mapped[str | None] = mapped_column(String(64))
    reconcile_quarantined_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reconcile_available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
    )
    reconcile_claim_token: Mapped[uuid.UUID | None] = mapped_column(Uuid())
    reconcile_lease_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    reconcile_miss_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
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
