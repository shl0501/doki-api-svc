"""결제 준비 호출의 입구가 하나인지 — 겹치는 요청·worker 가 서로의 결과를 덮지 않는다.

2026-10-29 F01 ①: worker 가 요청 경로와 같은 주문에 사전등록을 따로 걸고, 상태를 보지
않고 결과를 적어 요청 경로가 만든 READY 를 PREPARE_FAILED·PREPARING 으로 되돌릴 수
있었다. 그 주문으로 결제가 끝나면 확정도 보상도 일어나지 않는다.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import (
    PAYMENT_EXPIRED,
    PAYMENT_PREPARE_FAILED,
    PAYMENT_PREPARING,
    PAYMENT_READY,
    Payment,
)
from app.models.member.member import Member
from app.services.payment.errors import PaymentPrepareFailed
from app.services.payment.portone.errors import PortOneApiError, PortOneTransportError
from app.services.payment.prepare import PaymentPrepareConflict, prepare_payment
from app.services.payment.worker import PaymentWorker

pytestmark = pytest.mark.independent_transactions

KEY = "checkout-click-1"


class RefusingPortOne:
    """worker 가 사전등록을 걸면 4xx 로 거절당하는 경우(같은 paymentId 두 번째 등록)."""

    def __init__(self):
        self.calls = []

    async def pre_register_payment(self, **kwargs):
        self.calls.append(kwargs)
        raise PortOneApiError("ALREADY_EXISTS", "already pre-registered", status_code=409)


class DuringCallPortOne:
    """사전등록 호출 도중에 다른 일(worker 한 바퀴·같은 키 재요청)을 끼워 넣는다."""

    def __init__(self, during=None):
        self.during = during
        self.calls = []

    async def pre_register_payment(self, **kwargs):
        self.calls.append(kwargs)
        during, self.during = self.during, None
        if during is not None:
            await during()
        return {}


async def _seed(factory):
    async with factory() as db:
        db.add(Member(id=1, status="active"))
        db.add(CreditPackage(id=1, paid_credit=100, bonus_credit=10, price=3300))
        await db.commit()


async def _package(db):
    return await db.scalar(select(CreditPackage).where(CreditPackage.id == 1))


async def _prepare(factory, client, *, now=None):
    async with factory() as db:
        return await prepare_payment(
            db,
            client,
            member_id=1,
            package=await _package(db),
            idempotency_key=KEY,
            now=now,
        )


async def _order(factory):
    async with factory() as db:
        return await db.scalar(select(Payment).where(Payment.idempotency_key == KEY))


async def test_worker_does_not_pre_register_while_the_request_does(db_session_factory):
    await _seed(db_session_factory)
    worker_portone = RefusingPortOne()
    worker = PaymentWorker(
        db_session_factory, worker_portone, get_settings(), email_sender=None
    )
    request_portone = DuringCallPortOne(during=worker.run_once)

    payment = await _prepare(db_session_factory, request_portone)

    assert payment.status == PAYMENT_READY
    assert worker_portone.calls == []
    row = await _order(db_session_factory)
    assert row.status == PAYMENT_READY
    assert row.provider_call_holder is None


async def test_overlapping_request_with_the_same_key_does_not_call_twice(
    db_session_factory,
):
    await _seed(db_session_factory)
    second = DuringCallPortOne()
    outcome = {}

    async def second_request():
        try:
            await _prepare(db_session_factory, second)
        except PaymentPrepareConflict as exc:
            outcome["conflict"] = str(exc)

    first = DuringCallPortOne(during=second_request)
    payment = await _prepare(db_session_factory, first)

    assert payment.status == PAYMENT_READY
    assert len(first.calls) == 1 and second.calls == []
    assert "준비하고 있습니다" in outcome["conflict"]


async def test_request_that_lost_its_lease_neither_overwrites_nor_returns_a_window(
    db_session_factory,
):
    """제한 시간을 넘긴 첫 요청 대신 재요청이 준비를 끝냈다(여기서는 거절로).

    첫 요청은 그 결과를 READY 로 덮지 않고, READY 가 아닌 주문으로 결제창 값을 내지 않는다.
    """
    await _seed(db_session_factory)
    now = datetime.now(timezone.utc)
    late = now + timedelta(minutes=10)
    retry = RefusingPortOne()

    async def retry_after_lease():
        with pytest.raises(PaymentPrepareFailed):
            await _prepare(db_session_factory, retry, now=late)

    first = DuringCallPortOne(during=retry_after_lease)
    with pytest.raises(PaymentPrepareConflict):
        await _prepare(db_session_factory, first, now=now)

    assert len(retry.calls) == 1
    row = await _order(db_session_factory)
    assert row.status == PAYMENT_PREPARE_FAILED
    assert row.provider_call_holder is None


async def test_transport_failure_is_retried_by_the_same_key(db_session_factory):
    class FailingOnce(DuringCallPortOne):
        async def pre_register_payment(self, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                raise PortOneTransportError("timeout")
            return {}

    await _seed(db_session_factory)
    portone = FailingOnce()
    with pytest.raises(PortOneTransportError):
        await _prepare(db_session_factory, portone)
    row = await _order(db_session_factory)
    assert row.status == PAYMENT_PREPARING
    assert row.provider_call_holder is None

    payment = await _prepare(db_session_factory, portone)
    assert payment.status == PAYMENT_READY
    assert len(portone.calls) == 2


async def test_worker_expires_abandoned_preparing_order_without_calling(
    db_session_factory,
):
    await _seed(db_session_factory)
    now = datetime.now(timezone.utc)
    async with db_session_factory() as db:
        db.add(
            Payment(
                party_id=1,
                credit_package_id=1,
                order_no="dk_abandoned",
                idempotency_key="abandoned",
                provider="portone",
                status=PAYMENT_PREPARING,
                currency="KRW",
                amount=3300,
                expires_at=now - timedelta(seconds=1),
            )
        )
        db.add(
            Payment(
                party_id=1,
                credit_package_id=1,
                order_no="dk_in_flight",
                idempotency_key="in-flight",
                provider="portone",
                status=PAYMENT_PREPARING,
                currency="KRW",
                amount=3300,
                expires_at=now - timedelta(seconds=1),
                provider_call_held_until=now + timedelta(seconds=60),
            )
        )
        await db.commit()
    portone = RefusingPortOne()
    worker = PaymentWorker(db_session_factory, portone, get_settings(), email_sender=None)

    assert await worker.run_once() is True
    assert await worker.run_once() is False

    async with db_session_factory() as db:
        rows = {
            row.order_no: row.status
            for row in (await db.scalars(select(Payment))).all()
        }
    assert rows == {"dk_abandoned": PAYMENT_EXPIRED, "dk_in_flight": PAYMENT_PREPARING}
    assert portone.calls == []
