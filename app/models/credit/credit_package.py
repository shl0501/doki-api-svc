from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.credit.payment import Payment


class CreditPackage(Base):
    __tablename__ = "credit_package"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    paid_credit: Mapped[Optional[int]] = mapped_column(Integer)
    bonus_credit: Mapped[Optional[int]] = mapped_column(Integer)
    price: Mapped[Optional[int]] = mapped_column(Integer)
    #: 비어 있으면 상시 판매 상품이다. 값이 있으면 그 이름의 특가 창에서만 판다 —
    #: 일반 가격표(`/credits/packages`)에는 나오지 않는다.
    offer_code: Mapped[Optional[str]] = mapped_column(String(40), index=True)

    payments: Mapped[list["Payment"]] = relationship(back_populates="credit_package")
