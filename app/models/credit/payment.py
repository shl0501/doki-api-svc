from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.credit.billing_key import BillingKey
    from app.models.credit.credit_package import CreditPackage
    from app.models.member.member import Member


#: 포트원 `status` 를 그대로 쓴다. 우리 어휘로 번역하면 조회 응답·웹훅이 보내오는
#: 값과 대조할 때마다 매핑표를 양쪽으로 태워야 하고, 매핑에 없는 상태가 오면 조용히
#: 떨어진다. 그래서 대문자 표기까지 포트원 그대로다.
#:
#: `READY` 는 우리가 주문을 만든 시점에도 쓴다 — 결제창을 띄우기 전이라 포트원에는
#: 아직 결제가 없는 상태이고, 포트원도 사전등록만 된 건을 `READY` 라 부른다.
PAYMENT_READY = "READY"
PAYMENT_PAID = "PAID"
PAYMENT_FAILED = "FAILED"
PAYMENT_CANCELLED = "CANCELLED"
PAYMENT_PARTIAL_CANCELLED = "PARTIAL_CANCELLED"
#: 가상계좌를 발급했고 아직 입금 전. KG이니시스 가상계좌를 열면 이 상태로 머문다.
#: 크레딧은 `PAID` 가 되어야 나간다.
PAYMENT_VIRTUAL_ACCOUNT_ISSUED = "VIRTUAL_ACCOUNT_ISSUED"

#: 포트원에는 없는 **우리만의 상태**. "돈을 움직이는 호출을 보냈고 결과를 아직
#: 모른다". 빌링키 결제에만 생긴다(일반 결제는 서버가 돈을 움직이지 않는다).
#: 이 상태로 남은 행은 웹훅이나 결제조회로 반드시 정리되어야 한다.
PAYMENT_APPROVING = "APPROVING"


class Payment(Base):
    __tablename__ = "payment"
    __table_args__ = (
        # 주문번호가 곧 포트원 `paymentId` 이고 멱등성의 축이다. 같은 결과가 두 번
        # 들어와도(사용자 새로고침·웹훅 재전송) 두 번째는 이 제약이 막는다.
        Index("uq_payment_order_no", "order_no", unique=True),
        # transactionId 는 결제 전까지 없다. 부분취소는 별도 행을 만들지 않고
        # 이 행의 취소 누계로 적으므로 여기서도 유일하다.
        Index("uq_payment_provider_tid", "provider", "provider_payment_id", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    member_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("member.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    credit_package_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("credit_package.id"),
        nullable=False,
        index=True,
    )
    order_no: Mapped[Optional[str]] = mapped_column(String(100))
    provider: Mapped[Optional[str]] = mapped_column(String(50))
    #: 포트원 `transactionId`. 결제 전에는 비어 있다.
    #: 포트원의 `paymentId` 는 우리가 만드는 값이라 `order_no` 에 그대로 들어간다.
    provider_payment_id: Mapped[Optional[str]] = mapped_column(String(255))
    status: Mapped[Optional[str]] = mapped_column(String(50))
    currency: Mapped[Optional[str]] = mapped_column(String(10))
    amount: Mapped[Optional[int]] = mapped_column(Numeric(12, 2))

    #: 결제 수단(card·vbank·bank·cellphone…). 승인 응답이 알려준다.
    pay_method: Mapped[Optional[str]] = mapped_column(String(30))
    goods_name: Mapped[Optional[str]] = mapped_column(String(100))
    #: 정기결제로 승인했다면 어느 빌링키였는지. 일반 결제는 비어 있다.
    billing_key_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("billing_key.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    #: 적립한 크레딧을 **주문 시점 값으로 박아 둔다**. 패키지 구성은 나중에 바뀌고,
    #: 환불할 때 회수할 양은 그때가 아니라 팔았을 때의 양이다.
    granted_paid_credit: Mapped[Optional[int]] = mapped_column(Integer)
    granted_bonus_credit: Mapped[Optional[int]] = mapped_column(Integer)

    cancelled_amount: Mapped[Optional[int]] = mapped_column(Integer)
    receipt_url: Mapped[Optional[str]] = mapped_column(String(500))
    #: 실패했을 때 포트원이 준 오류 종류(`type`)와 사유. 문의가 오면 이것부터 본다.
    #: 나이스페이의 4자리 숫자 코드와 달리 포트원은 긴 대문자 문자열이다
    #: (`CANCELLABLE_AMOUNT_CONSISTENCY_BROKEN` 이 37자). 10자로 두면 잘린다.
    result_code: Mapped[Optional[str]] = mapped_column(String(50))
    result_msg: Mapped[Optional[str]] = mapped_column(String(255))
    #: 승인·취소 응답 원문. 나중에 대사·분쟁에서 우리가 무엇을 받았는지가 근거다.
    raw_response: Mapped[Optional[str]] = mapped_column(Text)

    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    member: Mapped[Optional["Member"]] = relationship(back_populates="payments")
    credit_package: Mapped["CreditPackage"] = relationship(back_populates="payments")
    billing_key: Mapped[Optional["BillingKey"]] = relationship(back_populates="payments")
