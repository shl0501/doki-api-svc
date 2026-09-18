from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.config import get_settings
from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import PAYMENT_PREPARING, PAYMENT_READY, Payment
from app.models.member.member import Member
from app.models.outbox_event import OUTBOX_PENDING, OUTBOX_SENT, OutboxEvent
from app.services.payment.outbox import PAYMENT_RECEIPT_EMAIL
from app.services.payment.worker import PaymentWorker


class NeverUsedPortOne:
    async def pre_register_payment(self, **kwargs):
        raise AssertionError("no preparing payment in this test")


class RecordingPortOne:
    def __init__(self):
        self.calls = []

    async def pre_register_payment(self, **kwargs):
        self.calls.append(kwargs)
        return {}


class RecordingSender:
    def __init__(self, error=None):
        self.error = error
        self.payloads = []

    async def send_receipt(self, payload):
        self.payloads.append(payload)
        if self.error is not None:
            raise self.error
        return "ses-message-1"


async def _event(factory):
    async with factory() as db:
        row = OutboxEvent(
            event_type=PAYMENT_RECEIPT_EMAIL,
            aggregate_type="payment",
            aggregate_id=1,
            deduplication_key="payment:1:receipt-email",
            payload={"to": "buyer@example.com", "paymentId": "dk_1"},
            available_at=datetime.now(timezone.utc),
        )
        db.add(row)
        await db.commit()
        return row.id


async def _preparing_payment(factory):
    now = datetime.now(timezone.utc)
    async with factory() as db:
        db.add(Member(id=1, status="active"))
        db.add(CreditPackage(id=1, paid_credit=100, bonus_credit=10, price=3300))
        await db.flush()
        row = Payment(
            member_id=1,
            credit_package_id=1,
            order_no="dk_prepare_1",
            idempotency_key="prepare-worker-1",
            provider="portone",
            status=PAYMENT_PREPARING,
            currency="KRW",
            amount=3300,
            goods_name="크레딧 110개",
            granted_paid_credit=100,
            granted_bonus_credit=10,
            prepare_available_at=now - timedelta(seconds=1),
            expires_at=now + timedelta(minutes=30),
        )
        db.add(row)
        await db.commit()
        return row.id


async def test_worker_recovers_preparing_payment(db_session_factory):
    payment_id = await _preparing_payment(db_session_factory)
    portone = RecordingPortOne()
    worker = PaymentWorker(
        db_session_factory, portone, get_settings(), email_sender=None
    )

    assert await worker.run_once() is True

    async with db_session_factory() as db:
        row = await db.scalar(select(Payment).where(Payment.id == payment_id))
        assert row.status == PAYMENT_READY
        assert row.portone_pre_registered_at is not None
        assert row.prepare_claim_token is None
    assert portone.calls == [
        {"payment_id": "dk_prepare_1", "total_amount": 3300, "currency": "KRW"}
    ]


async def test_worker_marks_email_sent_only_after_provider_accepts(db_session_factory):
    event_id = await _event(db_session_factory)
    sender = RecordingSender()
    worker = PaymentWorker(
        db_session_factory, NeverUsedPortOne(), get_settings(), sender
    )

    assert await worker.run_once() is True

    async with db_session_factory() as db:
        row = await db.scalar(select(OutboxEvent).where(OutboxEvent.id == event_id))
        assert row.status == OUTBOX_SENT
        assert row.provider_message_id == "ses-message-1"
        assert row.delivered_at is not None
    assert sender.payloads[0]["to"] == "buyer@example.com"


async def test_worker_requeues_when_provider_raises(db_session_factory, monkeypatch):
    event_id = await _event(db_session_factory)
    settings = get_settings()
    monkeypatch.setattr(settings, "payment_worker_max_attempts", 8, raising=False)
    worker = PaymentWorker(
        db_session_factory,
        NeverUsedPortOne(),
        settings,
        RecordingSender(RuntimeError("ses unavailable")),
    )

    assert await worker.run_once() is True

    async with db_session_factory() as db:
        row = await db.scalar(select(OutboxEvent).where(OutboxEvent.id == event_id))
        assert row.status == OUTBOX_PENDING
        assert row.attempts == 1
        assert "ses unavailable" in row.last_error
        assert row.delivered_at is None
