from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.credit.credit_history import CreditHistory
    from app.models.credit.credit_lot import CreditLot
    from app.models.member.member import Member


class UserCredit(Base):
    __tablename__ = "user_credit"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_user_credit_user"),
        CheckConstraint(
            "paid_credit >= 0 AND free_credit >= 0 AND total_credit >= 0",
            name="ck_user_credit_nonnegative",
        ),
        CheckConstraint(
            "total_credit = paid_credit + free_credit",
            name="ck_user_credit_total_matches",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    paid_credit: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    free_credit: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total_credit: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    member: Mapped["Member"] = relationship(back_populates="user_credits")
    # lot·원장은 지갑이 지워져도 남는다(DB `SET NULL`). ORM 은 지우지 않는다.
    credit_lots: Mapped[list["CreditLot"]] = relationship(
        back_populates="user_credit",
        passive_deletes=True,
    )
    histories: Mapped[list["CreditHistory"]] = relationship(
        back_populates="user_credit",
        passive_deletes=True,
    )
