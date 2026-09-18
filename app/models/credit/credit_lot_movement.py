from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Integer, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class CreditLotMovement(Base):
    """한 원장 행이 어느 lot을 얼마나 움직였는지 남기는 감사 기록."""

    __tablename__ = "credit_lot_movement"
    __table_args__ = (
        UniqueConstraint("credit_history_id", "credit_lot_id", name="uq_credit_lot_movement"),
        CheckConstraint("amount_delta <> 0", name="ck_credit_lot_movement_nonzero"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    credit_history_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("credit_history.id", ondelete="CASCADE"), nullable=False, index=True
    )
    credit_lot_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("credit_lot.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    amount_delta: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
