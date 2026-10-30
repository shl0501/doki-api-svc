from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Optional
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.models.credit.billing_key import BillingKey
    from app.models.credit.credit_package import CreditPackage


#: 포트원 `status` 를 그대로 쓴다. 우리 어휘로 번역하면 조회 응답·웹훅이 보내오는
#: 값과 대조할 때마다 매핑표를 양쪽으로 태워야 하고, 매핑에 없는 상태가 오면 조용히
#: 떨어진다. 그래서 대문자 표기까지 포트원 그대로다.
#:
#: 사전등록 요청을 보내기 전/결과를 확정하지 못한 로컬 상태. 이 상태의 행은
#: 복구 worker가 다시 사전등록한다. 결제창에는 절대 넘기지 않는다.
PAYMENT_PREPARING = "PREPARING"
#: 포트원이 사전등록을 확정 거절했다. 같은 paymentId로 결제창을 열지 않는다.
PAYMENT_PREPARE_FAILED = "PREPARE_FAILED"
#: 사전등록은 됐지만 우리 주문 내용과 충돌하는 정황이 있다. 자동 진행하지 않는다.
PAYMENT_PREPARE_CONFLICT = "PREPARE_CONFLICT"
#: 결제창을 열 수 있는 로컬 기한이 지났다. 이미 결제된 건은 조회로 PAID가 된다.
PAYMENT_EXPIRED = "EXPIRED"
#: 포트원 사전등록까지 끝나 결제창에 넘겨도 되는 상태.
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
#: 포트원에는 없는 **우리만의 상태**. "PG 에서는 결제됐는데 우리 쪽 확정(적립)이
#: 실패해 되돌리기로 했고, 그 취소 호출은 아직 끝나지 않았다". `complete.py` 의
#: 보상 취소가 outbox 에 일을 적으면서 이 상태를 남기고, worker 가 PG 취소를 끝내면
#: `CANCELLED` 로 바꾼다. 이 상태의 행은 다시 `PAID` 가 되지 않는다.
PAYMENT_CANCEL_REQUESTED = "CANCEL_REQUESTED"


class Payment(Base):
    __tablename__ = "payment"
    __table_args__ = (
        # 주문번호가 곧 포트원 `paymentId` 이고 멱등성의 축이다. 같은 결과가 두 번
        # 들어와도(사용자 새로고침·웹훅 재전송) 두 번째는 이 제약이 막는다.
        Index("uq_payment_order_no", "order_no", unique=True),
        # transactionId 는 결제 전까지 없다. 부분취소는 별도 행을 만들지 않고
        # 이 행의 취소 누계로 적으므로 여기서도 유일하다.
        Index("uq_payment_provider_tid", "provider", "provider_payment_id", unique=True),
        # 브라우저가 prepare 응답을 잃고 같은 요청을 다시 보내도 주문은 하나다.
        Index(
            "uq_payment_member_idempotency_key",
            "party_id",
            "idempotency_key",
            unique=True,
        ),
        # worker 가 전체 payment 표를 훑지 않고 기한 지난 준비 주문만 찾는다.
        Index(
            "ix_payment_preparing_expiry",
            "expires_at",
            "id",
            postgresql_where=text("status = 'PREPARING'"),
            sqlite_where=text("status = 'PREPARING'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    #: 거래 당사자(`models.member.party`). 탈퇴해도 결제 기록은 당사자에 남고, 탈퇴 뒤에 오는
    #: 확정·취소·환불도 이 행에서 처리한다.
    party_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("party.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    credit_package_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("credit_package.id"),
        nullable=False,
        index=True,
    )
    order_no: Mapped[Optional[str]] = mapped_column(String(100))
    #: 클라이언트의 결제 준비 요청 멱등성 키. 회원 범위에서 유일하다.
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(64))
    provider: Mapped[Optional[str]] = mapped_column(String(50))
    #: 포트원 `transactionId`. 결제 전에는 비어 있다.
    #: 포트원의 `paymentId` 는 우리가 만드는 값이라 `order_no` 에 그대로 들어간다.
    provider_payment_id: Mapped[Optional[str]] = mapped_column(String(255))
    status: Mapped[Optional[str]] = mapped_column(String(50))
    currency: Mapped[Optional[str]] = mapped_column(String(10))
    amount: Mapped[Optional[int]] = mapped_column(Numeric(12, 2))
    #: 결제창을 새로 열 수 있는 기한. 지난 주문은 새 paymentId로 다시 준비한다.
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    #: 결제사 호출(사전등록·PayPal 주문 생성·빌링키 결제)은 외부 HTTP라 DB와 원자적으로
    #: 묶을 수 없다. 아래 필드는 그 호출을 건 요청의 임대(`provider_call_holder`·
    #: `provider_call_held_until`)와 시도 기록이다
    #: (`app/services/payment/orders.py` 「멱등 키 주문과 외부 호출 임대」).
    provider_call_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    provider_call_holder: Mapped[Optional[UUID]] = mapped_column(Uuid(as_uuid=True))
    provider_call_held_until: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )
    provider_call_last_error: Mapped[Optional[str]] = mapped_column(String(64))
    #: 위 네 칸의 옛 이름(`prepare_` 는 처음 쓴 곳의 이름)이다. 이름 바꾸기 1단계(migration
    #: 161)라 `orders.transition()` 이 같은 값을 함께 쓰고 판정은 이 칸으로 한다 — 배포가
    #: 겹치는 동안 옛 릴리스가 이 칸만 읽고 쓴다(ADR-0021 Amendment 2026-10-31).
    prepare_attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    prepare_claim_token: Mapped[Optional[UUID]] = mapped_column(Uuid(as_uuid=True))
    prepare_claim_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    prepare_last_error_code: Mapped[Optional[str]] = mapped_column(String(64))
    portone_pre_registered_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True)
    )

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
    #: 취소 사유. 사용자가 스스로 취소한 것이든 관리자가 강제한 것이든 남긴다.
    cancel_reason: Mapped[Optional[str]] = mapped_column(String(255))
    #: **관리자가 강제로 취소했을 때만** 채워진다. 본인 취소는 NULL 이다.
    #:
    #: 이 값이 있다는 것은 평소 가드(본인 것만·크레딧이 온전할 때만)를 넘겨
    #: 취소했다는 뜻이므로, 나중에 "왜 이 결제가 취소됐나"를 따질 때 가장 먼저
    #: 보는 자리다. 누구인지는 호출자가 준 문자열을 그대로 담는다 — 관리자 계정
    #: 체계가 아직 없어 회원 id 로 묶을 수 없다.
    #:
    #: 부분취소를 여러 번 걸면 마지막 것만 남는다. 취소 건별 이력이 필요해지면
    #: 그때 별도 표로 뺀다 — 지금은 강제 취소 자체가 드물다.
    cancelled_by: Mapped[Optional[str]] = mapped_column(String(100))
    receipt_url: Mapped[Optional[str]] = mapped_column(String(500))
    #: 실패했을 때 포트원이 준 오류 종류(`type`)와 사유. 문의가 오면 이것부터 본다.
    #: 나이스페이의 4자리 숫자 코드와 달리 포트원은 긴 대문자 문자열이다
    #: (`CANCELLABLE_AMOUNT_CONSISTENCY_BROKEN` 이 37자). 10자로 두면 잘린다.
    result_code: Mapped[Optional[str]] = mapped_column(String(50))
    result_msg: Mapped[Optional[str]] = mapped_column(String(255))
    #: 승인·취소 응답 원문. 나중에 대사·분쟁에서 우리가 무엇을 받았는지가 근거다.
    raw_response: Mapped[Optional[str]] = mapped_column(Text)

    #: 인앱결제(provider `apple`·`google_play`)만 채운다. 포트원 결제는 비어 있다.
    #: 스토어 상품 ID(`com.dokilabs.credits.110` · `credits_110`).
    store_product_id: Mapped[Optional[str]] = mapped_column(String(255))
    #: 거래가 일어난 스토어 환경. 애플 `Production`·`Sandbox`, 구글 `Production`·`Test`.
    #: 운영 서버도 심사관의 샌드박스 결제를 지급하므로 정산에서 이 값으로 걸러 낸다.
    store_environment: Mapped[Optional[str]] = mapped_column(String(20))
    #: 사람이 스토어 콘솔에서 찾는 번호. 구글 `orderId`(GPA.…), 애플 `originalTransactionId`.
    store_order_id: Mapped[Optional[str]] = mapped_column(String(255))

    approved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    credit_package: Mapped["CreditPackage"] = relationship(back_populates="payments")
    billing_key: Mapped[Optional["BillingKey"]] = relationship(back_populates="payments")
