from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


OUTBOX_PENDING = "PENDING"
OUTBOX_PROCESSING = "PROCESSING"
OUTBOX_SENT = "SENT"
OUTBOX_DEAD = "DEAD"


class OutboxEvent(Base):
    """커밋된 도메인 변경에서 파생된 외부 side effect의 durable 작업."""

    __tablename__ = "outbox_event"
    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','SENT','DEAD')",
            name="ck_outbox_event_status",
        ),
        CheckConstraint("attempts >= 0", name="ck_outbox_event_attempts"),
        CheckConstraint(
            "(lease_token IS NULL AND locked_until IS NULL) OR "
            "(lease_token IS NOT NULL AND locked_until IS NOT NULL)",
            name="ck_outbox_event_lease",
        ),
        UniqueConstraint(
            "deduplication_key", name="uq_outbox_event_deduplication_key"
        ),
        Index("ix_outbox_event_due", "status", "available_at", "id"),
        Index("ix_outbox_event_expired_lease", "status", "locked_until", "id"),
        Index("ix_outbox_event_type_due", "event_type", "status", "available_at", "id"),
        Index("ix_outbox_event_type_lease", "event_type", "status", "locked_until", "id"),
    )

    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(50), nullable=False)
    aggregate_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    deduplication_key: Mapped[str] = mapped_column(String(200), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)

    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=OUTBOX_PENDING, server_default=OUTBOX_PENDING
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    lease_token: Mapped[Optional[UUID]] = mapped_column(Uuid(as_uuid=True))
    locked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    locked_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    last_error: Mapped[Optional[str]] = mapped_column(Text)
    provider_message_id: Mapped[Optional[str]] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
