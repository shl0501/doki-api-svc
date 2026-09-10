from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.credit.payment import Payment
    from app.models.member.member import Member

BILLING_KEY_ACTIVE = "active"
BILLING_KEY_EXPIRED = "expired"


class BillingKey(Base):
    """정기결제용 빌링키. 카드 정보 자체는 포트원이 들고 우리는 열쇠만 갖는다.

    카드번호·유효기간·비밀번호·생년월일은 **저장하지 않는다.** 그 이전에, 이 서버를
    지나가지도 않는다 — 포트원 V2 는 클라이언트 SDK 가 카드를 포트원에 직접 넘기고
    빌링키만 돌려준다. 여기 남는 카드 관련 값은 사용자가 자기 카드를 알아볼 수 있을
    만큼(발급사 이름과 마스킹된 번호)뿐이다.

    회원이 탈퇴하면 함께 지운다. 결제 원장(payment)은 법정 보존이라 남기지만,
    빌키는 "앞으로 결제할 수단"이라 남길 이유가 없고 남기면 위험하다.
    """

    __tablename__ = "billing_key"
    __table_args__ = (Index("uq_billing_key_bid", "bid", unique=True),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    #: 포트원 `billingKey`. 컬럼 이름이 `bid` 인 것은 나이스페이 시절의 잔재이고,
    #: 담기는 값은 PG 가 바뀌어도 "이 카드로 결제할 수 있는 열쇠"로 같다.
    bid: Mapped[str] = mapped_column(String(255), nullable=False)
    card_code: Mapped[Optional[str]] = mapped_column(String(10))
    card_name: Mapped[Optional[str]] = mapped_column(String(50))
    #: "123456******1234" 처럼 포트원이 마스킹해 준 값만 담는다.
    #: 우리가 번호를 잘라 만들지 않는다 — 자르려면 원본을 갖고 있어야 한다.
    masked_card_no: Mapped[Optional[str]] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=BILLING_KEY_ACTIVE
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expired_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    member: Mapped["Member"] = relationship(back_populates="billing_keys")
    payments: Mapped[list["Payment"]] = relationship(back_populates="billing_key")
