"""Latest complete Chat scalar snapshot and contiguous applied dialogue cursor."""
from sqlalchemy import BigInteger, Boolean, CheckConstraint, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ChatRunControlProjection(Base):
    __tablename__ = 'chat_run_control_projection'
    __table_args__ = (
        CheckConstraint('state_version >= 0 AND used_turns >= 0 AND assessed_through_turn >= 0 AND applied_through_turn >= 0', name='ck_run_control_counters'),
        CheckConstraint("status IN ('ACTIVE','RESOLVING','COMPLETED','ABANDONED')", name='ck_run_control_status'),
    )
    run_id: Mapped[str] = mapped_column(String(128), ForeignKey('chat_run_finalization.run_id', ondelete='CASCADE'), primary_key=True)
    state_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    state_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    admission_closed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    turn_limit: Mapped[int | None] = mapped_column(BigInteger)
    used_turns: Mapped[int] = mapped_column(BigInteger, nullable=False)
    assessed_through_turn: Mapped[int] = mapped_column(BigInteger, nullable=False)
    cutoff_turn: Mapped[int | None] = mapped_column(BigInteger)
    content_ref: Mapped[str] = mapped_column(String(128), nullable=False)
    applied_through_turn: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default='0')
