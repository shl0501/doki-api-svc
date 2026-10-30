from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.credit.credit_history import CreditHistory
    from app.models.credit.credit_lot import CreditLot


class UserCredit(Base):
    __tablename__ = "user_credit"
    __table_args__ = (
        UniqueConstraint("party_id", name="uq_user_credit_user"),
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
    #: 지갑의 주인인 거래 당사자. 탈퇴하면 남은 크레딧을 소멸로 적어 0 으로 만들고 지갑은 남긴다.
    party_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("party.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    paid_credit: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    free_credit: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total_credit: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")

    # 지갑은 당사자 파기 때만 지워지고 lot·원장은 DB `CASCADE` 로 함께 간다. ORM 은 따로 지우지 않는다.
    credit_lots: Mapped[list["CreditLot"]] = relationship(
        back_populates="user_credit",
        passive_deletes=True,
    )
    histories: Mapped[list["CreditHistory"]] = relationship(
        back_populates="user_credit",
        passive_deletes=True,
    )
