"""일반 결제 주문 생성과 PortOne 사전등록 사이의 장애 구간을 복구 가능하게 만든다."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.payment.orders import CURRENCY_KRW
from app.config import get_settings
from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import (
    PAYMENT_EXPIRED,
    PAYMENT_PREPARE_CONFLICT,
    PAYMENT_PREPARE_FAILED,
    PAYMENT_PREPARING,
    PAYMENT_READY,
    Payment,
)
from app.services.payment.orders import create_order, get_order
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import PortOneApiError, PortOneTransportError


class PaymentPrepareConflict(Exception):
    """같은 멱등성 키를 다른 상품에 쓰거나 끝난 준비 요청을 재사용했다."""


def _utc(value: datetime) -> datetime:
    """SQLite 테스트가 timezone 정보를 떼는 경우에도 같은 UTC 시각으로 비교한다."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


async def _by_idempotency(
    db: AsyncSession, *, member_id: int, idempotency_key: str
) -> Payment | None:
    return await db.scalar(
        select(Payment).where(
            Payment.member_id == member_id,
            Payment.idempotency_key == idempotency_key,
        )
    )


async def _create_or_reuse(
    db: AsyncSession,
    *,
    member_id: int,
    package: CreditPackage,
    idempotency_key: str,
    now: datetime,
    amount: int | None,
    currency: str,
    goods_name: str | None,
) -> Payment:
    existing = await _by_idempotency(
        db, member_id=member_id, idempotency_key=idempotency_key
    )
    if existing is not None:
        return existing
    try:
        payment = await create_order(
            db,
            member_id=member_id,
            package=package,
            status=PAYMENT_PREPARING,
            idempotency_key=idempotency_key,
            amount=amount,
            currency=currency,
            goods_name=goods_name,
            expires_at=now
            + timedelta(minutes=get_settings().payment_prepare_ttl_minutes),
        )
        payment.prepare_available_at = now
        await db.commit()
        return payment
    except IntegrityError:
        # 같은 회원의 동일 요청이 동시에 들어온 경우 unique 제약의 승자를 재사용한다.
        await db.rollback()
        winner = await _by_idempotency(
            db, member_id=member_id, idempotency_key=idempotency_key
        )
        if winner is None:
            raise
        return winner


async def prepare_payment(
    db: AsyncSession,
    client: PortOneClient,
    *,
    member_id: int,
    package: CreditPackage,
    idempotency_key: str,
    now: datetime | None = None,
    amount: int | None = None,
    currency: str = CURRENCY_KRW,
    goods_name: str | None = None,
) -> Payment:
    """주문을 남기고 사전등록 성공을 확인한 뒤에만 READY를 반환한다.

    `amount`·`currency` 는 해외(PayPal) 주문에서 서버가 지역 가격표로 정한 값이다
    (최소 단위 정수). 비우면 상품의 원화 가격이다.
    """
    now = now or datetime.now(timezone.utc)
    payment = await _create_or_reuse(
        db,
        member_id=member_id,
        package=package,
        idempotency_key=idempotency_key,
        now=now,
        amount=amount,
        currency=currency,
        goods_name=goods_name,
    )
    if payment.credit_package_id != package.id:
        raise PaymentPrepareConflict("같은 멱등성 키를 다른 상품에 사용할 수 없습니다.")
    expected_amount = int(package.price or 0) if amount is None else int(amount)
    if (payment.currency or CURRENCY_KRW) != currency or int(payment.amount or 0) != expected_amount:
        # 같은 키로 다른 나라(통화)나 바뀐 가격의 주문을 이어 쓰지 않는다 — 결제창에
        # 넘길 금액과 주문 금액이 어긋난다.
        raise PaymentPrepareConflict("결제 조건이 바뀌었습니다. 새로 요청해 주세요.")
    if payment.status == PAYMENT_READY:
        if payment.expires_at is not None and _utc(payment.expires_at) <= _utc(now):
            payment.status = PAYMENT_EXPIRED
            await db.commit()
            raise PaymentPrepareConflict("결제 준비 기한이 지났습니다. 새로 요청해 주세요.")
        return payment
    if payment.status in {
        PAYMENT_PREPARE_FAILED,
        PAYMENT_PREPARE_CONFLICT,
        PAYMENT_EXPIRED,
    }:
        raise PaymentPrepareConflict("이미 종료된 결제 준비 요청입니다. 새로 요청해 주세요.")
    if payment.status != PAYMENT_PREPARING:
        raise PaymentPrepareConflict("결제 준비 요청을 다시 사용할 수 없습니다.")

    # 생성 commit 뒤의 외부 호출이다. 이 시간에는 transaction/row lock을 잡지 않는다.
    await db.commit()
    order_id = payment.order_no or ""
    try:
        await client.pre_register_payment(
            payment_id=order_id,
            total_amount=int(payment.amount or 0),
            currency=payment.currency or CURRENCY_KRW,
        )
    except PortOneTransportError:
        locked = await get_order(db, order_id, lock=True)
        if locked is not None and locked.status == PAYMENT_PREPARING:
            locked.prepare_attempt_count += 1
            locked.prepare_last_error_code = "TRANSPORT"
            # 첫 재시도는 worker 의 backoff 첫 단계와 같은 간격으로 둔다.
            locked.prepare_available_at = now + timedelta(
                seconds=get_settings().payment_worker_backoff_base_seconds
            )
        await db.commit()
        raise
    except PortOneApiError as exc:
        locked = await get_order(db, order_id, lock=True)
        if locked is not None and locked.status == PAYMENT_PREPARING:
            locked.prepare_attempt_count += 1
            locked.prepare_last_error_code = exc.error_type[:64]
            locked.prepare_available_at = None
            locked.status = PAYMENT_PREPARE_FAILED
        await db.commit()
        raise

    locked = await get_order(db, order_id, lock=True)
    if locked is None:
        raise PaymentPrepareConflict("사전등록된 주문을 찾을 수 없습니다.")
    if locked.status == PAYMENT_PREPARING:
        locked.status = PAYMENT_READY
        locked.prepare_attempt_count += 1
        locked.prepare_available_at = None
        locked.prepare_last_error_code = None
        locked.portone_pre_registered_at = now
    await db.commit()
    return locked
