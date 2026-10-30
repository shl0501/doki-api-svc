"""결제사 호출 칸 이름 바꾸기 1단계 — 새 칸(`provider_call_*`)과 옛 칸(`prepare_*`)에 같이 쓴다.

옛 칸 이름의 `prepare_` 는 처음 쓴 곳(포트원 사전등록)의 이름이고, 지금은 PayPal 주문
생성·빌링키 결제도 같은 칸을 쓴다. 배포가 겹치는 동안 옛 릴리스는 옛 칸만 읽고 쓰므로
이번 단계는 두 칸에 같은 값을 쓰고 판정은 옛 칸으로 한다(ADR-0021 Amendment 2026-10-31).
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
                "holder": (row.provider_call_holder, row.prepare_claim_token),
                "held_until": (row.provider_call_held_until, row.prepare_claim_until),
                "attempts": (row.provider_call_attempts, row.prepare_attempt_count),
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


async def test_lease_is_written_to_both_column_names(db_session_factory):
    await _seed(db_session_factory)
    portone = SeeingPortOne(db_session_factory)

    payment = await _prepare(db_session_factory, portone)

    assert payment.status == PAYMENT_READY
    holder_new, holder_old = portone.during["holder"]
    assert holder_new is not None and holder_new == holder_old
    until_new, until_old = portone.during["held_until"]
    assert until_new is not None and until_new == until_old
    assert portone.during["attempts"] == (1, 1)

    row = await _order(db_session_factory)
    assert (row.provider_call_holder, row.prepare_claim_token) == (None, None)
    assert (row.provider_call_held_until, row.prepare_claim_until) == (None, None)
    assert (row.provider_call_attempts, row.prepare_attempt_count) == (1, 1)


async def test_failed_call_error_is_written_to_both_column_names(db_session_factory):
    await _seed(db_session_factory)
    portone = SeeingPortOne(
        db_session_factory,
        error=PortOneApiError("INVALID_REQUEST", "bad amount", status_code=400),
    )

    with pytest.raises(PortOneApiError):
        await _prepare(db_session_factory, portone)

    row = await _order(db_session_factory)
    assert row.status == PAYMENT_PREPARE_FAILED
    assert row.provider_call_last_error == "INVALID_REQUEST"
    assert row.prepare_last_error_code == "INVALID_REQUEST"


async def test_lease_held_by_the_previous_release_still_blocks(db_session_factory):
    """옛 릴리스가 옛 칸에만 적은 임대도 살아 있는 임대다 — 같은 키 재요청도 worker 도 손대지 않는다."""
    await _seed(db_session_factory)
    now = datetime.now(timezone.utc)
    async with db_session_factory() as db:
        db.add(
            Payment(
                party_id=1,
                credit_package_id=1,
                order_no="dk_old_release",
                idempotency_key=KEY,
                provider="portone",
                status=PAYMENT_PREPARING,
                currency="KRW",
                amount=3300,
                expires_at=now - timedelta(seconds=1),
                prepare_attempt_count=1,
                prepare_claim_until=now + timedelta(seconds=60),
            )
        )
        await db.commit()
    portone = SeeingPortOne(db_session_factory)

    with pytest.raises(PaymentPrepareConflict):
        await _prepare(db_session_factory, portone)
    worker = PaymentWorker(db_session_factory, portone, get_settings(), email_sender=None)
    assert await worker.run_once() is False

    assert portone.during is None, "옛 릴리스가 잡은 주문에 사전등록을 또 걸었다"
    assert (await _order(db_session_factory)).status == PAYMENT_PREPARING


def test_lease_length_setting_has_the_provider_call_name(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("PAYMENT_PROVIDER_CALL_LEASE_SECONDS", "300")

    assert Settings().payment_provider_call_lease_seconds == 300
