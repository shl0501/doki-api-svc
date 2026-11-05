"""결제사 호출 임대와 시도 기록은 `provider_call_*` 칸에 있다(ADR-0021 Amendment 2026-10-31).

임대는 호출 동안만 잡히고 결과를 적을 때 풀린다. 남이 잡은 임대는 같은 키 재요청도
worker 도 넘지 않는다.
"""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import (
    PAYMENT_PREPARE_FAILED,
    PAYMENT_PREPARING,
    PAYMENT_READY,
    Payment,
)
from app.models.member.member import Member
from app.services.payment.errors import PaymentPrepareFailed
from app.services.payment.portone.errors import PortOneApiError
from app.services.payment.prepare import PaymentPrepareConflict, prepare_payment
from app.services.payment.worker import PaymentWorker

pytestmark = pytest.mark.independent_transactions

KEY = "checkout-click-1"


class SeeingPortOne:
    """사전등록 호출 도중의 주문 행을 따로 읽어 둔다(임대를 잡은 동안의 칸 값)."""

    def __init__(self, factory, *, error=None):
        self.factory = factory
        self.error = error
        self.during = None

    async def pre_register_payment(self, **kwargs):
        async with self.factory() as db:
            row = await db.scalar(select(Payment).where(Payment.idempotency_key == KEY))
            self.during = {
                "holder": row.provider_call_holder,
                "held_until": row.provider_call_held_until,
                "attempts": row.provider_call_attempts,
            }
        if self.error is not None:
            raise self.error
        return {}


async def _seed(factory):
    async with factory() as db:
        db.add(Member(id=1, status="active"))
        db.add(CreditPackage(id=1, paid_credit=100, bonus_credit=10, price=3300))
        await db.commit()


async def _prepare(factory, client, *, now=None):
    async with factory() as db:
        package = await db.scalar(select(CreditPackage).where(CreditPackage.id == 1))
        return await prepare_payment(
            db, client, member_id=1, package=package, idempotency_key=KEY, now=now
        )


async def _order(factory):
    async with factory() as db:
        return await db.scalar(select(Payment).where(Payment.idempotency_key == KEY))


async def test_lease_is_held_during_the_call_and_released_after(db_session_factory):
    await _seed(db_session_factory)
    portone = SeeingPortOne(db_session_factory)

    payment = await _prepare(db_session_factory, portone)

    assert payment.status == PAYMENT_READY
    assert portone.during["holder"] is not None
    assert portone.during["held_until"] is not None
    assert portone.during["attempts"] == 1

    row = await _order(db_session_factory)
    assert row.provider_call_holder is None
    assert row.provider_call_held_until is None
    assert row.provider_call_attempts == 1


async def test_failed_call_error_is_recorded(db_session_factory):
    await _seed(db_session_factory)
    portone = SeeingPortOne(
        db_session_factory,
        error=PortOneApiError("INVALID_REQUEST", "bad amount", status_code=400),
    )

    with pytest.raises(PaymentPrepareFailed):
        await _prepare(db_session_factory, portone)

    row = await _order(db_session_factory)
    assert row.status == PAYMENT_PREPARE_FAILED
    assert row.provider_call_last_error == "INVALID_REQUEST"
    assert row.provider_call_holder is None


async def test_lease_held_by_another_request_blocks(db_session_factory):
    """다른 요청이 잡은 임대는 살아 있는 동안 같은 키 재요청도 worker 도 손대지 않는다."""
    await _seed(db_session_factory)
    now = datetime.now(timezone.utc)
    async with db_session_factory() as db:
        db.add(
            Payment(
                party_id=1,
                credit_package_id=1,
                order_no="dk_in_call",
                idempotency_key=KEY,
                provider="portone",
                status=PAYMENT_PREPARING,
                currency="KRW",
                amount=3300,
                expires_at=now - timedelta(seconds=1),
                provider_call_attempts=1,
                provider_call_held_until=now + timedelta(seconds=60),
            )
        )
        await db.commit()
    portone = SeeingPortOne(db_session_factory)

    with pytest.raises(PaymentPrepareConflict):
        await _prepare(db_session_factory, portone)
    worker = PaymentWorker(db_session_factory, portone, get_settings(), email_sender=None)
    assert await worker.run_once() is False

    assert portone.during is None, "남이 잡은 주문에 사전등록을 또 걸었다"
    assert (await _order(db_session_factory)).status == PAYMENT_PREPARING


def test_lease_length_setting_has_the_provider_call_name(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("PAYMENT_PROVIDER_CALL_LEASE_SECONDS", "300")

    assert Settings().payment_provider_call_lease_seconds == 300
