"""결제 사전등록 복구와 결제 알림 outbox를 소비하는 lease worker."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.payment.orders import CURRENCY_KRW
from app.config import Settings, get_settings
from app.models.credit.payment import (
    PAYMENT_EXPIRED,
    PAYMENT_PREPARE_FAILED,
    PAYMENT_PREPARING,
    PAYMENT_READY,
    Payment,
)
from app.models.outbox_event import (
    OUTBOX_DEAD,
    OUTBOX_PENDING,
    OUTBOX_PROCESSING,
    OUTBOX_SENT,
    OutboxEvent,
)
from app.services.payment.email import PaymentEmailSender
from app.services.payment.outbox import PAYMENT_RECEIPT_EMAIL
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import PortOneApiError, PortOneTransportError

logger = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _backoff(attempt: int) -> timedelta:
    settings = get_settings()
    # 지수는 8 에서 멈춘다 — 시도 횟수가 커져도 곱이 끝없이 자라지 않게 한다.
    grown = settings.payment_worker_backoff_base_seconds * (2 ** min(max(attempt - 1, 0), 8))
    return timedelta(seconds=min(settings.payment_worker_backoff_max_seconds, grown))


@dataclass(frozen=True)
class PrepareClaim:
    payment_id: int
    order_no: str
    amount: int
    currency: str
    token: UUID
    attempt: int


@dataclass(frozen=True)
class OutboxClaim:
    event_id: int
    event_type: str
    payload: dict
    token: UUID
    attempt: int


async def claim_prepare(
    db: AsyncSession, *, now: datetime, lease_seconds: int
) -> PrepareClaim | None:
    row = await db.scalar(
        select(Payment)
        .where(
            Payment.status == PAYMENT_PREPARING,
            Payment.prepare_available_at.is_not(None),
            Payment.prepare_available_at <= now,
            or_(Payment.prepare_claim_until.is_(None), Payment.prepare_claim_until <= now),
        )
        .order_by(Payment.prepare_available_at, Payment.id)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if row is None:
        await db.commit()
        return None
    if row.expires_at is not None and _utc(row.expires_at) <= _utc(now):
        row.status = PAYMENT_EXPIRED
        row.prepare_available_at = None
        await db.commit()
        return None
    token = uuid4()
    row.prepare_claim_token = token
    row.prepare_claim_until = now + timedelta(seconds=lease_seconds)
    row.prepare_attempt_count += 1
    claim = PrepareClaim(
        payment_id=row.id,
        order_no=row.order_no or "",
        amount=int(row.amount or 0),
        currency=row.currency or CURRENCY_KRW,
        token=token,
        attempt=row.prepare_attempt_count,
    )
    await db.commit()
    return claim


async def finish_prepare(
    db: AsyncSession,
    claim: PrepareClaim,
    *,
    status: str,
    error_code: str | None = None,
    retry_at: datetime | None = None,
) -> None:
    row = await db.scalar(
        select(Payment)
        .where(Payment.id == claim.payment_id, Payment.prepare_claim_token == claim.token)
        .with_for_update()
    )
    if row is None:
        await db.commit()
        return
    row.status = status
    row.prepare_last_error_code = error_code
    row.prepare_available_at = retry_at
    row.prepare_claim_token = None
    row.prepare_claim_until = None
    if status == PAYMENT_READY:
        row.portone_pre_registered_at = _now()
    await db.commit()


async def claim_outbox(
    db: AsyncSession, *, now: datetime, lease_seconds: int
) -> OutboxClaim | None:
    row = await db.scalar(
        select(OutboxEvent)
        .where(
            OutboxEvent.event_type == PAYMENT_RECEIPT_EMAIL,
            or_(
                (OutboxEvent.status == OUTBOX_PENDING) & (OutboxEvent.available_at <= now),
                (OutboxEvent.status == OUTBOX_PROCESSING)
                & (OutboxEvent.locked_until <= now),
            )
        )
        .order_by(OutboxEvent.available_at, OutboxEvent.id)
        .with_for_update(skip_locked=True)
        .limit(1)
    )
    if row is None:
        await db.commit()
        return None
    token = uuid4()
    row.status = OUTBOX_PROCESSING
    row.attempts += 1
    row.lease_token = token
    row.locked_at = now
    row.locked_until = now + timedelta(seconds=lease_seconds)
    claim = OutboxClaim(row.id, row.event_type, dict(row.payload), token, row.attempts)
    await db.commit()
    return claim


async def finish_outbox(
    db: AsyncSession,
    claim: OutboxClaim,
    *,
    provider_message_id: str | None = None,
    error: str | None = None,
    max_attempts: int,
) -> None:
    row = await db.scalar(
        select(OutboxEvent)
        .where(OutboxEvent.id == claim.event_id, OutboxEvent.lease_token == claim.token)
        .with_for_update()
    )
    if row is None:
        await db.commit()
        return
    row.lease_token = None
    row.locked_at = None
    row.locked_until = None
    if error is None:
        row.status = OUTBOX_SENT
        row.provider_message_id = provider_message_id
        row.delivered_at = _now()
        row.last_error = None
    else:
        row.status = OUTBOX_DEAD if row.attempts >= max_attempts else OUTBOX_PENDING
        row.available_at = _now() + _backoff(row.attempts)
        row.last_error = error[:4000]
    await db.commit()


class PaymentWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        client: PortOneClient,
        settings: Settings,
        email_sender: PaymentEmailSender | None,
    ):
        self._sessions = session_factory
        self._client = client
        self._settings = settings
        self._email_sender = email_sender
        self._task: asyncio.Task | None = None
        self._stopping = asyncio.Event()

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="payment-worker")

    async def stop(self) -> None:
        self._stopping.set()
        if self._task is not None:
            await self._task

    async def _run(self) -> None:
        while not self._stopping.is_set():
            did_work = False
            try:
                did_work = await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("payment worker iteration failed")
            if did_work:
                continue
            try:
                await asyncio.wait_for(
                    self._stopping.wait(),
                    timeout=self._settings.payment_worker_poll_seconds,
                )
            except TimeoutError:
                pass

    async def run_once(self) -> bool:
        async with self._sessions() as db:
            claim = await claim_prepare(
                db,
                now=_now(),
                lease_seconds=self._settings.payment_worker_lease_seconds,
            )
        if claim is not None:
            await self._process_prepare(claim)
            return True
        if self._email_sender is None:
            return False
        async with self._sessions() as db:
            event = await claim_outbox(
                db,
                now=_now(),
                lease_seconds=self._settings.payment_worker_lease_seconds,
            )
        if event is None:
            return False
        await self._process_outbox(event)
        return True

    async def _process_prepare(self, claim: PrepareClaim) -> None:
        try:
            await self._client.pre_register_payment(
                payment_id=claim.order_no,
                total_amount=claim.amount,
                currency=claim.currency,
            )
        except PortOneTransportError:
            async with self._sessions() as db:
                await finish_prepare(
                    db,
                    claim,
                    status=PAYMENT_PREPARING,
                    error_code="TRANSPORT",
                    retry_at=_now() + _backoff(claim.attempt),
                )
        except PortOneApiError as exc:
            async with self._sessions() as db:
                await finish_prepare(
                    db,
                    claim,
                    status=PAYMENT_PREPARE_FAILED,
                    error_code=exc.error_type[:64],
                )
        else:
            async with self._sessions() as db:
                await finish_prepare(db, claim, status=PAYMENT_READY)

    async def _process_outbox(self, claim: OutboxClaim) -> None:
        try:
            if claim.event_type != PAYMENT_RECEIPT_EMAIL:
                raise ValueError(f"unsupported outbox event: {claim.event_type}")
            message_id = await self._email_sender.send_receipt(claim.payload)  # type: ignore[union-attr]
        except Exception as exc:
            logger.exception("payment outbox delivery failed event=%s", claim.event_id)
            async with self._sessions() as db:
                await finish_outbox(
                    db,
                    claim,
                    error=f"{type(exc).__name__}: {exc}",
                    max_attempts=self._settings.payment_worker_max_attempts,
                )
        else:
            async with self._sessions() as db:
                await finish_outbox(
                    db,
                    claim,
                    provider_message_id=message_id,
                    max_attempts=self._settings.payment_worker_max_attempts,
                )
