"""결제 확정 transaction에 외부 알림 작업을 함께 기록한다."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.payment.orders import CURRENCY_KRW
from app.models.member.member import Member
from app.models.outbox_event import OutboxEvent


PAYMENT_RECEIPT_EMAIL = "payment.receipt.email"


async def enqueue_payment_receipt_email(db: AsyncSession, *, payment) -> None:
    """결제 완료 메일 작업을 현재 transaction에 멱등하게 추가한다.

    메일 주소가 없는 회원은 보낼 수 없으므로 작업을 만들지 않는다. PG가 보내는
    카드 영수증과 별개로, 이 이벤트는 우리 서비스의 크레딧 지급 내역 안내용이다.
    """
    if payment.member_id is None or payment.id is None:
        return
    dedupe = f"payment:{payment.id}:receipt-email"
    exists = await db.scalar(
        select(OutboxEvent.id).where(OutboxEvent.deduplication_key == dedupe)
    )
    if exists is not None:
        return
    email = await db.scalar(select(Member.email).where(Member.id == payment.member_id))
    if not email:
        return
    db.add(
        OutboxEvent(
            event_type=PAYMENT_RECEIPT_EMAIL,
            aggregate_type="payment",
            aggregate_id=payment.id,
            deduplication_key=dedupe,
            payload={
                "to": email,
                "paymentId": payment.order_no,
                "orderName": payment.goods_name,
                "amount": int(payment.amount or 0),
                "currency": payment.currency or CURRENCY_KRW,
                "paidCredit": int(payment.granted_paid_credit or 0),
                "bonusCredit": int(payment.granted_bonus_credit or 0),
                "receiptUrl": payment.receipt_url,
            },
        )
    )
