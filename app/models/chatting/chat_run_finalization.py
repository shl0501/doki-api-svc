from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON, Uuid

from app.db.base import Base


class ChatRunFinalization(Base):
    __tablename__ = "chat_run_finalization"
    __table_args__ = (
        CheckConstraint(
            "state IN ('idle','pending','running','succeeded')",
            name="ck_chat_run_finalization_state",
        ),
        CheckConstraint(
            "request_version >= 0 AND attempt_count >= 0 AND failure_count >= 0 AND (claimed_version IS NULL OR claimed_version >= 0)",
            name="ck_chat_run_finalization_counters",
        ),
        CheckConstraint(
            "state != 'running' OR (lease_token IS NOT NULL AND lease_until IS NOT NULL AND claimed_version IS NOT NULL)",
            name="ck_chat_run_finalization_lease",
        ),
        Index("ix_chat_run_finalization_due", "state", "available_at", "run_id"),
        Index("ix_chat_run_finalization_lease", "state", "lease_until"),
        Index("ix_chat_run_finalization_pair", "member_id", "character_id", "state"),
        Index("ix_lifecycle_delivery_due", "available_at", "run_id",
              postgresql_where=text("state IN ('pending','running') AND lifecycle_dispatched_at IS NULL")),
        Index("ix_lifecycle_unacknowledged", "run_id",
              postgresql_where=text("lifecycle_operation_id IS NOT NULL AND lifecycle_acknowledged_at IS NULL")),
        Index("ix_lifecycle_completion_inbox", "state", "available_at", "run_id",
              postgresql_where=text("lifecycle_completion_payload IS NOT NULL")),
    )
    run_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("member.id", ondelete="CASCADE"), nullable=False
    )
    character_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("character.id", ondelete="CASCADE"), nullable=False
    )
    stage_uid: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    affinity_base: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB, "postgresql")
    )
    state: Mapped[str] = mapped_column(
        String(16), default="idle", server_default="idle", nullable=False
    )
    force_finalize: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    close_without_settlement: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    request_version: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    claimed_version: Mapped[int | None] = mapped_column(Integer)
    requested_turn_no: Mapped[int | None] = mapped_column(Integer)
    attempt_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    failure_count: Mapped[int] = mapped_column(
        Integer, default=0, server_default="0", nullable=False
    )
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    lease_token: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(64))
    settlement: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB, "postgresql")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        nullable=False,
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lifecycle_operation_id: Mapped[str | None] = mapped_column(String(128), unique=True)
    lifecycle_command_kind: Mapped[str | None] = mapped_column(String(32))
    lifecycle_request: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    lifecycle_dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lifecycle_result_digest: Mapped[str | None] = mapped_column(String(64))
    lifecycle_applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lifecycle_ack_pending_token: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True))
    lifecycle_acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lifecycle_completion_payload: Mapped[dict | None] = mapped_column(
        JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
    )
    lifecycle_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
