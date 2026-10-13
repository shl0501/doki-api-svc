"""결제 확정 transaction에 외부 side effect 작업을 함께 기록한다.

두 종류가 있다.

    payment.receipt.email          결제 완료 안내 메일. 확정(적립)과 같은 transaction 에 적는다.
    payment.compensating-cancel    PG 에서는 결제됐는데 우리 확정이 실패해 되돌려야 하는 건.

보상 취소를 outbox 로 돌리는 이유: 그 취소가 필요한 순간은 정의상 "우리 쪽이 방금
실패한 순간"이다. 그때 요청 처리 중에 PG HTTP 를 한 번 쏘고 끝내면, 가장 믿을 수 없는
때에 가장 믿을 수 없는 방법을 쓰는 것이다 — 취소마저 실패하면 돈은 빠졌고 크레딧은
없고 아무도 다시 시도하지 않는다. outbox 에 적어 두면 worker 가 될 때까지 다시 건다.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.payment.orders import CURRENCY_KRW
from app.models.member.member import Member
from app.models.outbox_event import OutboxEvent


PAYMENT_RECEIPT_EMAIL = "payment.receipt.email"
PAYMENT_COMPENSATING_CANCEL = "payment.compensating-cancel"


async def _exists(db: AsyncSession, dedupe: str) -> bool:
    return (
        await db.scalar(select(OutboxEvent.id).where(OutboxEvent.deduplication_key == dedupe))
    ) is not None


async def enqueue_payment_receipt_email(db: AsyncSession, *, payment) -> None:
    """결제 완료 메일 작업을 현재 transaction에 멱등하게 추가한다.

    메일 주소가 없는 회원은 보낼 수 없으므로 작업을 만들지 않는다. PG가 보내는
    카드 영수증과 별개로, 이 이벤트는 우리 서비스의 크레딧 지급 내역 안내용이다.
    """
    if payment.member_id is None or payment.id is None:
        return
    dedupe = f"payment:{payment.id}:receipt-email"
    if await _exists(db, dedupe):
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


async def enqueue_compensating_cancel(
    db: AsyncSession,
    *,
    payment,
    provider: str,
    reference: str,
    reason: str,
) -> bool:
    """PG 취소(환불) 작업을 현재 transaction 에 멱등하게 추가한다. 추가했으면 True.

    `provider` 는 `portone`·`paypal`, `reference` 는 그 PG 에서 취소를 거는 식별자다
    (포트원은 paymentId=주문번호, PayPal 은 capture id). worker 가 PG 를 부르고,
    성공하면 주문을 `CANCELLED` 로 옮긴다(`worker.record_compensation_done`).
    """
    if payment.id is None:
        return False
    dedupe = f"payment:{payment.id}:compensating-cancel"
    if await _exists(db, dedupe):
        return False
    payload: dict[str, Any] = {
        "provider": provider,
        "paymentId": payment.order_no,
        "reference": reference,
        "reason": reason,
        "amount": int(payment.amount or 0),
    }
    db.add(
        OutboxEvent(
            event_type=PAYMENT_COMPENSATING_CANCEL,
            aggregate_type="payment",
            aggregate_id=payment.id,
            deduplication_key=dedupe,
            payload=payload,
        )
    )
    return True
