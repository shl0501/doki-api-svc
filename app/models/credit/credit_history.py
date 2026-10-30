from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.credit.user_credit import UserCredit


class CreditHistory(Base):
    __tablename__ = "credit_history"
    __table_args__ = (
        Index(
            "uq_credit_history_member_idempotency",
            "party_id",
            "idempotency_key",
            unique=True,
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: 거래 당사자(`models.member.party`). 탈퇴해도 이 기록은 당사자에 남는다.
    party_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("party.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_credit_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("user_credit.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    transaction_type: Mapped[Optional[str]] = mapped_column(String(50))
    change_amount: Mapped[Optional[int]] = mapped_column(Integer)
    paid_amount: Mapped[Optional[int]] = mapped_column(Integer)
    free_amount: Mapped[Optional[int]] = mapped_column(Integer)
    paid_balance_after: Mapped[Optional[int]] = mapped_column(Integer)
    free_balance_after: Mapped[Optional[int]] = mapped_column(Integer)
    reason: Mapped[Optional[str]] = mapped_column(String(255))
    reference_type: Mapped[Optional[str]] = mapped_column(String(50))
    reference_id: Mapped[Optional[int]] = mapped_column(BigInteger)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    user_credit: Mapped["UserCredit"] = relationship(back_populates="histories")
