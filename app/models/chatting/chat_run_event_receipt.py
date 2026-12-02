"""Immutable event identities and locally durable apply/ACK intent."""
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Index, String, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db.base import Base


class ChatRunEventReceipt(Base):
    __tablename__ = 'chat_run_event_receipt'
    __table_args__ = (
        UniqueConstraint('job_id', 'attempt', 'terminal_event_id', name='uq_run_event_generation'),
        CheckConstraint("state IN ('deferred','applied','quarantined')", name='ck_run_event_state'),
        CheckConstraint("NOT ack_pending OR state IN ('applied','quarantined')", name='ck_run_event_ack_ended'),
        CheckConstraint('(claim_token IS NULL) = (claim_until IS NULL)', name='ck_run_event_claim_pair'),
        Index('ix_run_event_ack_due', 'ack_pending', 'next_due'),
        Index('ix_run_event_apply_due', 'state', 'next_due'),
        Index('ix_run_event_run_turn', 'run_id', 'turn_no'),
        Index('uq_run_event_state_version', 'run_id', 'state_version', unique=True,
              postgresql_where=text('job_id IS NULL'), sqlite_where=text('job_id IS NULL')),
    )
    event_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    run_id: Mapped[str] = mapped_column(String(128), nullable=False)
    job_id: Mapped[str | None] = mapped_column(String(128))
    attempt: Mapped[int | None] = mapped_column(BigInteger)
    terminal_event_id: Mapped[str | None] = mapped_column(String(128))
    state_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    turn_no: Mapped[int | None] = mapped_column(BigInteger)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    state: Mapped[str] = mapped_column(String(16), nullable=False, default='deferred')
    payload: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, 'postgresql'))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ack_pending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default='false')
    claim_token: Mapped[str | None] = mapped_column(String(128))
    claim_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_due: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    error_code: Mapped[str | None] = mapped_column(String(64))
