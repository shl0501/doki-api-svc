"""결제 확정의 경주 — 웹훅과 `/complete` 가 같은 주문에 동시에 올 때.

2026-10-13 dev 실측: 웹훅이 먼저 PAID 로 확정·적립했는데, 뒤이은 `/complete` 가 잠금
전에 읽어 둔 낡은 객체(세션 `expire_on_commit=False`)로 READY 라 보고 다시 적립하려다
유니크 제약에 걸렸고, 그 예외를 "적립 실패"로 오판해 **결제를 전액 취소**했다. 크레딧은
이미 들어간 채였다. 이 파일은 그 모양을 그대로 재현하고, 전이가 조건부 UPDATE 로 바뀐
뒤에는 진 쪽이 아무것도 하지 않음을 고정한다.

세션 둘을 따로 쓴다 — 하나는 `/complete` 경로, 하나는 웹훅. 포트원 조회 대역이 응답을
돌려주기 **직전에** 웹훅 쪽을 끼워 넣어 "조회 HTTP 동안 웹훅이 먼저 확정"을 만든다.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import (
    PAYMENT_CANCEL_REQUESTED,
    PAYMENT_CANCELLED,
    PAYMENT_PAID,
    PAYMENT_READY,
    Payment,
)
from app.models.member.member import Member
from app.models.outbox_event import OUTBOX_SENT, OutboxEvent
from app.services.credit import get_balance, grant_credits
from app.services.payment.complete import (
    complete_payment,
    confirm_paid,
    request_compensating_cancel,
)
from app.services.payment.orders import PROVIDER_PORTONE, get_order
from app.services.payment.outbox import PAYMENT_COMPENSATING_CANCEL
from app.services.payment.worker import PaymentWorker
from tests.routes.test_payments_api import _paid_payload

ORDER = "dk_race_0001"


class PortOneWithHook:
    """조회 응답을 내기 직전에 `before_reply` 를 한 번 실행하는 포트원 대역."""

    def __init__(self, payload: dict, before_reply: Callable[[], Awaitable[None]] | None = None):
        self.payload = payload
        self.before_reply = before_reply
        self.calls: list[tuple] = []

    async def get_payment(self, *, payment_id):
        self.calls.append(("get_payment", payment_id))
        if self.before_reply is not None:
            hook, self.before_reply = self.before_reply, None
            await hook()
        return self.payload

    async def cancel_payment(self, *, payment_id, reason, amount=None):
        self.calls.append(("cancel", payment_id, reason, amount))
        return {"cancellation": {"id": "cancel_1", "status": "SUCCEEDED", "totalAmount": 3300}}

    async def pre_register_payment(self, **kwargs):
        return {}


async def _seed_ready_order(factory) -> None:
    async with factory() as db:
        db.add(Member(id=1, status="active"))
        db.add(CreditPackage(id=1, paid_credit=300, bonus_credit=30, price=3300))
        await db.flush()
        db.add(
            Payment(
                member_id=1,
                credit_package_id=1,
                order_no=ORDER,
                provider=PROVIDER_PORTONE,
                status=PAYMENT_READY,
                currency="KRW",
                amount=3300,
                goods_name="크레딧 330개",
                granted_paid_credit=300,
                granted_bonus_credit=30,
            )
        )
        await db.commit()


async def _grant_count(factory) -> int:
    async with factory() as db:
        return int(
            await db.scalar(
                select(func.count()).select_from(CreditHistory).where(
                    CreditHistory.idempotency_key.like("payment:%:grant")
                )
            )
        )


@pytest.mark.independent_transactions
async def test_webhook_first_then_stale_complete_grants_once_and_cancels_nothing(
    db_session_factory,
):
    """사고 재현. 확정 경로가 조회 중에 웹훅에게 전이를 뺏기면 **아무것도 하지 않는다**."""
    await _seed_ready_order(db_session_factory)
    payload = _paid_payload(order_id=ORDER, amount=3300)
    settings = get_settings()

    async def webhook_confirms_first():
        async with db_session_factory() as other:
            result = await confirm_paid(other, order_no=ORDER, payload=payload, settings=settings)
            assert result.applied is True

    stub = PortOneWithHook(payload, before_reply=webhook_confirms_first)

    async with db_session_factory() as db:
        # 확정 경로가 조회 전에 읽어 둔 객체는 READY 다. 예전에는 이 객체가 잠금 뒤에도
        # 그대로 쓰여 "아직 READY" 로 보였다.
        stale = await get_order(db, ORDER)
        assert stale.status == PAYMENT_READY
        payment = await complete_payment(db, stub, settings, order_id=ORDER)
        assert payment.status == PAYMENT_PAID

    assert not any(c[0] == "cancel" for c in stub.calls), "이긴 쪽이 있는데 취소했다"
    assert await _grant_count(db_session_factory) == 1
    async with db_session_factory() as db:
        total, paid, free = await get_balance(db, 1)
        assert (total, paid, free) == (330, 300, 30)
        assert await db.scalar(select(func.count()).select_from(OutboxEvent).where(
            OutboxEvent.event_type == PAYMENT_COMPENSATING_CANCEL
        )) == 0


@pytest.mark.independent_transactions
async def test_complete_first_then_webhook_grants_once(db_session_factory):
    """반대 순서. 웹훅이 뒤에 오면 전이에 져서 `applied=False` 고 적립하지 않는다."""
    await _seed_ready_order(db_session_factory)
    payload = _paid_payload(order_id=ORDER, amount=3300)
    settings = get_settings()
    stub = PortOneWithHook(payload)

    async with db_session_factory() as db:
        payment = await complete_payment(db, stub, settings, order_id=ORDER)
        assert payment.status == PAYMENT_PAID

    async with db_session_factory() as other:
        result = await confirm_paid(other, order_no=ORDER, payload=payload, settings=settings)
        assert result.applied is False
        assert result.payment.status == PAYMENT_PAID

    assert await _grant_count(db_session_factory) == 1


@pytest.mark.independent_transactions
async def test_two_confirms_on_one_stale_session_grant_once(db_session_factory):
    """같은 세션이 commit 뒤 낡은 객체를 들고 있어도 전이는 DB 값으로 판단한다."""
    await _seed_ready_order(db_session_factory)
    payload = _paid_payload(order_id=ORDER, amount=3300)
    settings = get_settings()

    async with db_session_factory() as db:
        stale = await get_order(db, ORDER)
        await db.commit()
        async with db_session_factory() as other:
            assert (await confirm_paid(other, order_no=ORDER, payload=payload, settings=settings)).applied
        assert stale.status == PAYMENT_READY, "세션이 낡은 객체를 들고 있는 상황이어야 의미가 있다"
        result = await confirm_paid(db, order_no=ORDER, payload=payload, settings=settings)
        assert result.applied is False
        assert result.payment.status == PAYMENT_PAID
        assert stale.status == PAYMENT_PAID, "DB 값으로 다시 읽혀야 한다"

    assert await _grant_count(db_session_factory) == 1


@pytest.mark.independent_transactions
async def test_grant_failure_requests_cancel_through_outbox(db_session_factory, monkeypatch):
    """적립이 진짜로 실패하면 되돌린다 — 요청 안에서가 아니라 장부+outbox 로."""
    await _seed_ready_order(db_session_factory)
    payload = _paid_payload(order_id=ORDER, amount=3300)
    settings = get_settings()

    async def boom(*args, **kwargs):
        raise RuntimeError("ledger is down")

    monkeypatch.setattr("app.services.payment.complete.grant_credits", boom)
    stub = PortOneWithHook(payload)

    async with db_session_factory() as db:
        with pytest.raises(RuntimeError):
            await complete_payment(db, stub, settings, order_id=ORDER)

    assert not any(c[0] == "cancel" for c in stub.calls), "취소를 요청 안에서 직접 불렀다"
    async with db_session_factory() as db:
        payment = await get_order(db, ORDER, fresh=True)
        assert payment.status == PAYMENT_CANCEL_REQUESTED
        assert payment.cancel_reason == "크레딧 적립 실패"
        event = await db.scalar(
            select(OutboxEvent).where(OutboxEvent.event_type == PAYMENT_COMPENSATING_CANCEL)
        )
        assert event is not None
        assert event.payload["paymentId"] == ORDER

    # 그 사이 Paid 웹훅이 와도 CANCEL_REQUESTED 는 다시 PAID 가 되지 않는다.
    monkeypatch.undo()
    async with db_session_factory() as other:
        late = await confirm_paid(other, order_no=ORDER, payload=payload, settings=settings)
        assert late.applied is False
        assert late.payment.status == PAYMENT_CANCEL_REQUESTED

    worker = PaymentWorker(db_session_factory, stub, settings, None)
    assert await worker.run_once() is True
    assert [c for c in stub.calls if c[0] == "cancel"] == [("cancel", ORDER, "크레딧 적립 실패", None)]
    async with db_session_factory() as db:
        payment = await get_order(db, ORDER, fresh=True)
        assert payment.status == PAYMENT_CANCELLED
        assert payment.cancelled_at is not None
        assert int(payment.cancelled_amount or 0) == 3300
        event = await db.scalar(select(OutboxEvent).where(OutboxEvent.event_type == PAYMENT_COMPENSATING_CANCEL))
        assert event.status == OUTBOX_SENT
        total, _, _ = await get_balance(db, 1)
        assert total == 0
    assert await worker.run_once() is False, "같은 취소를 두 번 걸면 안 된다"


@pytest.mark.independent_transactions
async def test_compensation_is_refused_once_someone_else_confirmed(db_session_factory):
    """되돌리려는 순간 다른 경로가 이미 PAID 로 확정했다면 취소를 적지 않는다."""
    await _seed_ready_order(db_session_factory)
    payload = _paid_payload(order_id=ORDER, amount=3300)
    settings = get_settings()
    async with db_session_factory() as other:
        assert (await confirm_paid(other, order_no=ORDER, payload=payload, settings=settings)).applied

    async with db_session_factory() as db:
        moved = await request_compensating_cancel(
            db, order_no=ORDER, provider=PROVIDER_PORTONE, reference=ORDER, reason="테스트"
        )
        assert moved is None
        assert await db.scalar(select(func.count()).select_from(OutboxEvent).where(
            OutboxEvent.event_type == PAYMENT_COMPENSATING_CANCEL
        )) == 0
        assert (await get_order(db, ORDER, fresh=True)).status == PAYMENT_PAID


@pytest.mark.independent_transactions
async def test_grant_credits_with_same_key_returns_existing_history(db_session_factory):
    """멱등 키가 같은 두 번째 적립은 실패가 아니라 첫 내역을 그대로 낸다."""
    async with db_session_factory() as db:
        db.add(Member(id=1, status="active"))
        await db.commit()
        first = await grant_credits(
            db, member_id=1, paid=10, bonus=1, idempotency_key="payment:1:grant"
        )
        await db.commit()
        second = await grant_credits(
            db, member_id=1, paid=10, bonus=1, idempotency_key="payment:1:grant"
        )
        await db.commit()
        assert second.id == first.id
        total, paid, free = await get_balance(db, 1)
        assert (total, paid, free) == (11, 10, 1)
