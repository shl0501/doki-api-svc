"""결제 사전등록 복구와 결제 outbox(영수증 메일·보상 취소)를 소비하는 lease worker."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.payment.orders import CURRENCY_KRW, PROVIDER_PORTONE, transition
from app.config import Settings, get_settings
from app.models.credit.payment import (
    PAYMENT_CANCEL_REQUESTED,
    PAYMENT_CANCELLED,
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
from app.services.payment.outbox import PAYMENT_COMPENSATING_CANCEL, PAYMENT_RECEIPT_EMAIL
from app.services.payment.paypal import PROVIDER_PAYPAL, PayPalClient
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import PortOneApiError, PortOneTransportError

logger = logging.getLogger(__name__)

#: 포트원이 "이미 취소된 결제"라고 답하는 오류 종류. 보상 취소에서는 성공과 같다 —
#: 누군가(콘솔·앞선 시도) 먼저 되돌린 것이고, 우리가 바라던 상태다.
_ALREADY_CANCELLED_TYPES = frozenset({"PAYMENT_ALREADY_CANCELLED"})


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
    db: AsyncSession,
    *,
    now: datetime,
    lease_seconds: int,
    event_types: tuple[str, ...] = (PAYMENT_RECEIPT_EMAIL,),
) -> OutboxClaim | None:
    row = await db.scalar(
        select(OutboxEvent)
        .where(
            OutboxEvent.event_type.in_(list(event_types)),
            or_(
                (OutboxEvent.status == OUTBOX_PENDING) & (OutboxEvent.available_at <= now),
                (OutboxEvent.status == OUTBOX_PROCESSING)
                & (OutboxEvent.locked_until <= now),
            ),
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
        if row.status == OUTBOX_DEAD and row.event_type == PAYMENT_COMPENSATING_CANCEL:
            logger.error(
                "payment %s 보상 취소가 %s번 실패해 포기했다 — 수동 환불 필요: %s",
                claim.payload.get("paymentId"),
                row.attempts,
                row.last_error,
            )
    await db.commit()


async def record_compensation_done(
    db: AsyncSession, *, order_no: str, response: dict[str, Any] | None
) -> Payment | None:
    """PG 취소가 끝난 보상 건을 `CANCELLED` 로 적는다.

    `CANCEL_REQUESTED → CANCELLED` 조건부 전이다. 크레딧은 회수하지 않는다 — 보상 취소는
    확정(적립) transaction 이 롤백된 뒤에만 적히므로 이 주문으로 나간 크레딧이 없다.
    여기서 `revoke_credits` 를 부르면 다른 구매의 크레딧을 깎는다.
    """
    cancellation = (response or {}).get("cancellation")
    cancellation = cancellation if isinstance(cancellation, dict) else {}
    values: dict[str, Any] = {"cancelled_at": _now()}
    if response is not None:
        values["raw_response"] = json.dumps(response, ensure_ascii=False)[:65535]
    moved = await transition(
        db,
        order_no=order_no,
        to=PAYMENT_CANCELLED,
        from_statuses=(PAYMENT_CANCEL_REQUESTED,),
        **values,
    )
    if moved is not None and moved.cancelled_amount is None:
        moved.cancelled_amount = int(cancellation.get("totalAmount") or moved.amount or 0)
    await db.commit()
    if moved is None:
        logger.error(
            "payment %s PG 취소는 됐는데 주문이 CANCEL_REQUESTED 가 아니다 — 사람이 확인해야 한다",
            order_no,
        )
    return moved


class PaymentWorker:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        client: PortOneClient,
        settings: Settings,
        email_sender: PaymentEmailSender | None,
        *,
        paypal: PayPalClient | None = None,
    ):
        self._sessions = session_factory
        self._client = client
        self._paypal = paypal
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

    def _handled_event_types(self) -> tuple[str, ...]:
        # 보상 취소는 메일 공급자와 무관하게 항상 처리한다 — 돈이 걸린 일이다.
        types: list[str] = [PAYMENT_COMPENSATING_CANCEL]
        if self._email_sender is not None:
            types.append(PAYMENT_RECEIPT_EMAIL)
        return tuple(types)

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
        async with self._sessions() as db:
            event = await claim_outbox(
                db,
                now=_now(),
                lease_seconds=self._settings.payment_worker_lease_seconds,
                event_types=self._handled_event_types(),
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
            if claim.event_type == PAYMENT_RECEIPT_EMAIL:
                message_id = await self._email_sender.send_receipt(claim.payload)  # type: ignore[union-attr]
            elif claim.event_type == PAYMENT_COMPENSATING_CANCEL:
                message_id = await self._compensate(claim.payload)
            else:
                raise ValueError(f"unsupported outbox event: {claim.event_type}")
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

    async def _compensate(self, payload: dict[str, Any]) -> str | None:
        """PG 에 취소(환불)를 걸고 주문을 `CANCELLED` 로 적는다. 실패는 예외로 올려 재시도한다."""
        provider = str(payload.get("provider") or PROVIDER_PORTONE)
        order_no = str(payload.get("paymentId") or "")
        reference = str(payload.get("reference") or order_no)
        reason = str(payload.get("reason") or "compensating cancel")
        if not order_no:
            raise ValueError("compensating cancel without paymentId")

        response: dict[str, Any] | None
        message_id: str | None
        if provider == PROVIDER_PORTONE:
            try:
                response = await self._client.cancel_payment(payment_id=reference, reason=reason)
            except PortOneApiError as exc:
                if exc.error_type not in _ALREADY_CANCELLED_TYPES:
                    raise
                response = None
            cancellation = (response or {}).get("cancellation")
            message_id = (
                str(cancellation.get("id") or "") or None
                if isinstance(cancellation, dict)
                else None
            )
        elif provider == PROVIDER_PAYPAL:
            if self._paypal is None:
                raise RuntimeError("PayPal client is not configured for compensation")
            response = await self._paypal.refund_capture(
                capture_id=reference, order_no=order_no, note=reason
            )
            message_id = str(response.get("id") or "") or None
        else:
            raise ValueError(f"unknown provider for compensation: {provider}")

        async with self._sessions() as db:
            await record_compensation_done(db, order_no=order_no, response=response)
        logger.warning("payment %s 보상 취소 완료 (%s, 사유: %s)", order_no, provider, reason)
        return message_id
