"""일반 결제 주문 생성과 결제사 준비 호출(포트원 사전등록·PayPal 주문 생성)을 잇는다.

## 준비 호출의 입구는 요청 경로 하나다

결제창 값은 `POST /payments/prepare` 응답으로만 사용자에게 간다. 그래서 준비 호출을
다시 거는 것도 같은 멱등 키로 다시 부른 요청이다. worker 는 준비 호출을 걸지 않고,
아무도 다시 부르지 않은 채 기한이 지난 준비 주문을 `EXPIRED` 로 닫기만 한다.

같은 주문에 요청이 겹치면(버튼 두 번, 응답을 잃은 재시도) 외부 호출 임대
(`orders.claim_call_lease`)를 잡은 한쪽만 외부 호출을 건다. 임대는
외부 호출 제한 시간보다 길다. 요청 프로세스가 호출 중에 죽으면 임대가 끝난 뒤 다음
재요청이 다시 잡는다.

## 준비 단계 전이도 `transition()` 으로만 한다

PREPARING → READY·PREPARE_FAILED·EXPIRED, READY → EXPIRED 는 모두 조건부 UPDATE 한
문장이다. 준비 결과는 임대 표시가 자기 것일 때만 적는다 — 임대를 잃은 호출은 아무것도
덮어쓰지 않는다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.services.payment.orders import CURRENCY_KRW, PROVIDER_PORTONE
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
from app.errors import Conflict
from app.services.payment.credit_expiry import read_purchase_expiry
from app.services.payment.errors import PaymentPrepareFailed
from app.services.payment.orders import (
    call_lease_free,
    claim_call_lease,
    create_keyed_order,
    finish_call_lease,
    get_order,
    transition,
)
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import PortOneApiError, PortOneTransportError


logger = logging.getLogger(__name__)


class PaymentPrepareConflict(Conflict):
    """같은 멱등성 키를 다른 상품에 쓰거나 끝난 준비 요청을 재사용했다. 409, 옛 detail 은 문장."""

    code = "PAYMENT_PREPARE_CONFLICT"


def _utc(value: datetime) -> datetime:
    """SQLite 테스트가 timezone 정보를 떼는 경우에도 같은 UTC 시각으로 비교한다."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


async def create_prepare_order(
    db: AsyncSession,
    *,
    member_id: int,
    package: CreditPackage,
    idempotency_key: str,
    now: datetime,
    amount: int | None,
    currency: str,
    goods_name: str | None,
    provider: str = PROVIDER_PORTONE,
) -> Payment:
    """멱등 키의 PREPARING 주문을 만들거나, 이미 있으면 그 주문을 낸다.

    적립할 만료 설정을 못 읽으면 결제창을 열지 않는다(`CreditGrantUnavailable`).
    """
    await read_purchase_expiry(db)
    return await create_keyed_order(
        db,
        member_id=member_id,
        idempotency_key=idempotency_key,
        package=package,
        status=PAYMENT_PREPARING,
        amount=amount,
        currency=currency,
        goods_name=goods_name,
        provider=provider,
        expires_at=now + timedelta(minutes=get_settings().payment_prepare_ttl_minutes),
    )


async def expire_prepare(db: AsyncSession, *, order_no: str, now: datetime) -> Payment | None:
    """기한이 지난 준비 주문을 `EXPIRED` 로 닫는다. 임대가 살아 있으면 닫지 않는다.

    `EXPIRED` 도 확정 가능한 상태라(`complete.CLAIMABLE_STATUSES`) 결제창을 이미 연
    사용자가 늦게 결제해도 확정된다. 커밋하지 않는다.
    """
    return await transition(
        db,
        order_no=order_no,
        to=PAYMENT_EXPIRED,
        from_statuses=(PAYMENT_PREPARING, PAYMENT_READY),
        where=(Payment.expires_at <= now, call_lease_free(now)),
        provider_call_holder=None,
        provider_call_held_until=None,
    )


async def claim_prepare_lease(
    db: AsyncSession, payment: Payment, *, now: datetime
) -> UUID:
    """재사용 판정을 거쳐 PREPARING 주문의 준비 임대를 잡고 확정한다.

    READY 면 준비가 끝난 것이라 임대 없이 그대로 쓰면 되므로 호출자가 먼저 거른다.
    기한이 지났거나 끝난 주문, 다른 요청이 임대 중인 주문은 `PaymentPrepareConflict`.
    """
    order_no = payment.order_no or ""
    if payment.expires_at is not None and _utc(payment.expires_at) <= _utc(now):
        await expire_prepare(db, order_no=order_no, now=now)
        await db.commit()
        raise PaymentPrepareConflict("결제 준비 기한이 지났습니다. 새로 요청해 주세요.")
    if payment.status in {
        PAYMENT_PREPARE_FAILED,
        PAYMENT_PREPARE_CONFLICT,
        PAYMENT_EXPIRED,
    }:
        raise PaymentPrepareConflict("이미 종료된 결제 준비 요청입니다. 새로 요청해 주세요.")
    if payment.status != PAYMENT_PREPARING:
        raise PaymentPrepareConflict("결제 준비 요청을 다시 사용할 수 없습니다.")

    claimed = await claim_call_lease(
        db, order_no=order_no, status=PAYMENT_PREPARING, now=now
    )
    # 외부 호출 동안 트랜잭션·행 잠금을 잡지 않도록 여기서 끊는다.
    await db.commit()
    if claimed is None or claimed.provider_call_holder is None:
        raise PaymentPrepareConflict("결제를 준비하고 있습니다. 잠시 뒤 다시 시도해 주세요.")
    return claimed.provider_call_holder


async def finish_prepare_lease(
    db: AsyncSession,
    *,
    order_no: str,
    token: UUID,
    to: str,
    **values,
) -> Payment | None:
    """임대가 아직 자기 것일 때만 준비 결과를 적고 임대를 푼다. 커밋하지 않는다.

    임대를 잃었으면(제한 시간을 넘겨 다른 요청이 잡았거나 기한으로 닫힘) `None` 이다.
    """
    return await finish_call_lease(
        db, order_no=order_no, token=token, from_status=PAYMENT_PREPARING, to=to, **values
    )


async def require_ready(db: AsyncSession, *, order_no: str) -> Payment:
    """임대를 잃은 요청의 끝. 다른 요청이 READY 로 끝냈으면 그 주문을 쓰고, 아니면 409.

    READY 가 아닌 주문은 내지 않는다 — 라우트가 그 값으로 결제창을 열면 확정도 보상도
    없는 결제가 생긴다.
    """
    current = await get_order(db, order_no, fresh=True)
    if current is None or current.status != PAYMENT_READY:
        raise PaymentPrepareConflict("결제 준비가 끝나지 않았습니다. 다시 요청해 주세요.")
    return current


async def reuse_ready(db: AsyncSession, payment: Payment, *, now: datetime) -> Payment:
    """이미 READY 인 주문을 같은 키로 다시 부른 경우. 기한이 지났으면 닫는다."""
    if payment.expires_at is not None and _utc(payment.expires_at) <= _utc(now):
        await expire_prepare(db, order_no=payment.order_no or "", now=now)
        await db.commit()
        raise PaymentPrepareConflict("결제 준비 기한이 지났습니다. 새로 요청해 주세요.")
    return payment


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

    READY 가 아닌 주문은 반환하지 않는다 — 라우트가 그 값으로 결제창을 열면 확정도
    보상도 없는 결제가 생긴다.

    `amount`·`currency` 는 해외(PayPal) 주문에서 서버가 지역 가격표로 정한 값이다
    (최소 단위 정수). 비우면 상품의 원화 가격이다.
    """
    now = now or datetime.now(timezone.utc)
    payment = await create_prepare_order(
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
        return await reuse_ready(db, payment, now=now)

    token = await claim_prepare_lease(db, payment, now=now)
    order_no = payment.order_no or ""
    try:
        await client.pre_register_payment(
            payment_id=order_no,
            total_amount=int(payment.amount or 0),
            currency=payment.currency or CURRENCY_KRW,
        )
    except PortOneTransportError:
        # 사전등록이 됐는지 모른다. PREPARING 으로 두고 같은 키 재요청이 다시 건다.
        await finish_prepare_lease(
            db,
            order_no=order_no,
            token=token,
            to=PAYMENT_PREPARING,
            provider_call_last_error="TRANSPORT",
        )
        await db.commit()
        raise
    except PortOneApiError as exc:
        await finish_prepare_lease(
            db,
            order_no=order_no,
            token=token,
            to=PAYMENT_PREPARE_FAILED,
            provider_call_last_error=exc.error_type[:64],
        )
        await db.commit()
        logger.exception("portone pre-register 실패")
        raise PaymentPrepareFailed(str(exc)) from exc

    ready = await finish_prepare_lease(
        db,
        order_no=order_no,
        token=token,
        to=PAYMENT_READY,
        provider_call_last_error=None,
        portone_pre_registered_at=now,
    )
    await db.commit()
    if ready is None:
        return await require_ready(db, order_no=order_no)
    return ready
