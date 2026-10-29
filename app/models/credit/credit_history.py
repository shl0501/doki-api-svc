from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.member.member import Member
    from app.models.credit.user_credit import UserCredit


class CreditHistory(Base):
    __tablename__ = "credit_history"
    __table_args__ = (
        Index(
            "uq_credit_history_member_idempotency",
            "member_id",
            "idempotency_key",
            unique=True,
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # 탈퇴해도 원장은 남긴다(`services.member.delete`). 회원·지갑 끈만 비운다.
    member_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    user_credit_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("user_credit.id", ondelete="SET NULL"),
        nullable=True,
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

    member: Mapped[Optional["Member"]] = relationship(back_populates="credit_histories")
    user_credit: Mapped[Optional["UserCredit"]] = relationship(back_populates="histories")
