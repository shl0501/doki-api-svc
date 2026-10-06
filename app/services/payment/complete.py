"""결제 결과를 포트원에 직접 물어 확정하고 크레딧을 적립한다.

## 나이스페이 때와 무엇이 달라졌나

나이스페이는 결제창이 **우리 서버로** 인증 결과를 POST 했고, 우리가 그 폼의 서명을
검증한 뒤 승인 API 를 불러야 비로소 돈이 빠졌다. 그래서 "승인 요청은 보냈는데 응답을
못 받았다"는 위험 구간이 있었고, 서명 검증을 빼먹으면 누구나 "5만원 결제 성공"을
POST 할 수 있었다.

포트원 V2 는 결제창에서 **이미 결제까지 끝난 상태**로 클라이언트에 돌아온다.
클라이언트는 우리에게 "이 주문 끝났으니 확인해 달라"고 알려 줄 뿐이고, 서버는 그
말을 하나도 믿지 않고 `GET /payments/{paymentId}` 로 **포트원에 직접 묻는다**.

    나이스페이   결제창 → 우리 서버(서명 검증) → 승인 API → 돈이 빠짐
    포트원       결제창 → 돈이 빠짐 → 클라이언트가 알림 → 우리가 조회로 확인

그래서 이 파일에는 서명 검증이 없다. 검증할 것이 없어서가 아니라, **클라이언트가
보내온 값을 아예 쓰지 않기 때문**이다. 클라이언트가 주는 것은 주문번호 하나뿐이고
그건 우리가 만들어 준 값이다. 위조해 봐야 남의 주문번호를 넣는 것인데, 그건 조회
결과가 그 주문의 진짜 상태를 돌려주므로 아무것도 얻지 못한다.

## 조회는 몇 번을 다시 해도 안전하다

조회는 상태를 바꾸지 않는다. 그래서 응답을 못 받으면 그냥 다시 물으면 된다 —
나이스페이의 `approving` 같은 "결과를 모르는" 상태가 일반 결제에는 생기지 않는다.
그 상태가 필요한 곳은 서버가 돈을 움직이는 빌링키 결제뿐이다(`billing.py`).

## 결제는 됐는데 적립이 실패하면

돈만 받고 크레딧을 안 준 상태다. 그대로 두지 않고 **결제를 취소한다**(보상 거래).
취소마저 실패하면 로그로 크게 남긴다 — 사람이 손으로 환불해야 하는 유일한 경우다.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models.credit.payment import (
    PAYMENT_FAILED,
    PAYMENT_PAID,
    PAYMENT_READY,
    PAYMENT_VIRTUAL_ACCOUNT_ISSUED,
    Payment,
)
from app.services import app_settings
from app.services.credit import grant_credits
from app.services.payment.outbox import enqueue_payment_receipt_email
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import PortOneApiError, PortOneError
from app.services.payment.orders import CURRENCY_KRW, get_order

logger = logging.getLogger(__name__)

#: 포트원이 "그런 결제 없다"고 답하는 오류 종류. 결제창을 띄우기만 하고 닫았을 때
#: 나온다 — 실패가 아니라 **아직 아무 일도 없었다**는 뜻이라 주문을 건드리지 않는다.
_NOT_FOUND_TYPES = frozenset({"PAYMENT_NOT_FOUND"})


class PaymentConflict(PortOneError):
    """이미 처리됐거나 지금 처리 중인 주문이다."""


class PaymentAmountMismatch(PortOneError):
    """포트원이 알려 준 결제 금액이 우리가 만든 주문의 금액과 다르다."""


def _pay_method(payload: dict[str, Any]) -> str | None:
    """`method.type` 에서 사람이 읽을 만한 부분만 남긴다.

    포트원은 `PaymentMethodCard`·`PaymentMethodVirtualAccount` 처럼 접두사를 붙여
    보낸다. 컬럼은 30자라 접두사를 그대로 담으면 긴 수단에서 잘린다.
    """
    method = payload.get("method")
    if not isinstance(method, dict):
        return None
    raw = str(method.get("type") or "")
    trimmed = raw.removeprefix("PaymentMethod")
    return trimmed[:30] or None


def _failure(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    """(코드, 사유). 카드사가 준 코드가 있으면 그것을 우선한다 — 문의 대응에 쓴다."""
    failure = payload.get("failure")
    if not isinstance(failure, dict):
        return None, None
    code = str(failure.get("pgCode") or "")[:50] or None
    message = (
        str(failure.get("reason") or failure.get("pgMessage") or "")[:255] or None
    )
    return code, message


def record_result(payment: Payment, payload: dict[str, Any]) -> None:
    """조회·취소 응답 원문과 실패 사유를 주문 행에 남긴다.

    원문을 통째로 남기는 이유는 대사·분쟁에서 "우리가 무엇을 받았는지"가 유일한
    근거이기 때문이다.
    """
    code, message = _failure(payload)
    if code is not None:
        payment.result_code = code
    if message is not None:
        payment.result_msg = message
    payment.raw_response = json.dumps(payload, ensure_ascii=False)[:65535]


def payment_total(payload: dict[str, Any]) -> int:
    """포트원 응답에서 결제 총액을 꺼낸다.

    `amount` 는 스칼라가 아니라 객체다(`{"total": …, "taxFree": …, "cancelled": …}`).
    나이스페이의 평평한 `amount` 를 그대로 기대하고 `int(payload["amount"])` 를 쓰면
    TypeError 가 난다.
    """
    amount = payload.get("amount")
    if isinstance(amount, dict):
        return int(amount.get("total") or 0)
    return int(amount or 0)


def payment_currency(payload: dict[str, Any]) -> str:
    """포트원 응답의 결제 통화. `PaidPayment.currency` 는 필수 필드다."""
    return str(payload.get("currency") or "").strip().upper()


def matches_order(payment: Payment, payload: dict[str, Any]) -> bool:
    """포트원이 알려 준 금액·통화가 우리 주문과 **둘 다** 같은가.

    금액만 보면 99 USD(센트)로 만든 주문이 99 JPY 로 결제돼도 통과한다. 통화가 다르면
    같은 숫자라도 다른 돈이다.
    """
    return payment_total(payload) == int(payment.amount or 0) and payment_currency(
        payload
    ) == (payment.currency or CURRENCY_KRW).upper()


async def finalize_paid(
    db: AsyncSession,
    *,
    payment: Payment,
    payload: dict[str, Any],
    settings: Settings,
) -> Payment:
    """결제된 건을 `PAID` 로 확정하고 크레딧을 적립한다. 커밋은 호출자가 한다.

    확정 경로와 웹훅 경로가 함께 쓴다. **이미 `PAID` 면 아무것도 하지 않는다** —
    이 함수가 멱등성의 마지막 방벽이다.
    """
    if payment.status == PAYMENT_PAID:
        return payment

    payment.status = PAYMENT_PAID
    payment.provider_payment_id = (
        str(payload.get("transactionId") or "") or payment.provider_payment_id
    )
    payment.pay_method = _pay_method(payload) or payment.pay_method
    payment.receipt_url = str(payload.get("receiptUrl") or "")[:500] or None
    payment.approved_at = datetime.now(timezone.utc)
    record_result(payment, payload)

    if payment.member_id is None:
        # 탈퇴한 회원의 결제가 뒤늦게 확정됐다. 적립할 대상이 없다.
        logger.error(
            "payment %s paid but member is gone — 수동 환불 필요", payment.order_no
        )
        await db.flush()
        return payment

    await grant_credits(
        db,
        member_id=payment.member_id,
        paid=int(payment.granted_paid_credit or 0),
        bonus=int(payment.granted_bonus_credit or 0),
        # 담아 둔 값을 거치지 않는다 — 정책을 바꾼 직후의 적립이 옛 만료일로 나가면 안 된다.
        bonus_expire_days=await app_settings.read_in_transaction(
            db, app_settings.CREDIT_BONUS_EXPIRE_DAYS
        ),
        paid_expire_months=await app_settings.read_in_transaction(
            db, app_settings.CREDIT_PAID_EXPIRE_MONTHS
        ),
        reason=f"결제 적립: {payment.goods_name or payment.order_no}",
        reference_type="payment",
        reference_id=payment.id,
        idempotency_key=f"payment:{payment.id}:grant",
    )
    await enqueue_payment_receipt_email(db, payment=payment)
    await db.flush()
    return payment


async def compensating_cancel(
    client: PortOneClient, *, payment_id: str, reason: str
) -> None:
    """결제는 됐는데 우리 쪽에서 못 마쳤을 때 되돌린다."""
    try:
        await client.cancel_payment(payment_id=payment_id, reason=reason)
        logger.warning("payment %s 결제 후 적립 실패 — 자동 취소했다", payment_id)
    except PortOneError:
        logger.exception(
            "payment %s 결제됐고 적립도 취소도 실패했다 — 수동 환불 필요", payment_id
        )


async def complete_payment(
    db: AsyncSession,
    client: PortOneClient,
    settings: Settings,
    *,
    order_id: str,
) -> Payment:
    """주문 한 건을 포트원에 물어 최종 상태로 만들고 `Payment` 를 낸다.

    결제 실패(사용자 취소·카드사 거절)도 예외가 아니라 `FAILED` 인 Payment 로 낸다 —
    호출자가 사용자에게 사유를 보여 줘야 하기 때문이다. 예외는 "우리가 처리할 수
    없는 상황"(주문 없음·금액 불일치·통신 두절)에만 쓴다.
    """
    # 조회 HTTP 동안 행 잠금과 DB connection을 잡지 않는다. 먼저 존재 여부만 보고
    # transaction을 닫은 뒤 PortOne에 묻고, 결과를 적용할 때 다시 잠근다.
    payment = await get_order(db, order_id)
    if payment is None:
        # 우리가 만들지 않은 주문번호다. 남의 장난이거나 다른 상점의 결제다.
        raise PaymentConflict(f"알 수 없는 주문번호다: {order_id}")

    if payment.status == PAYMENT_PAID:
        await db.commit()
        return payment  # 같은 알림이 두 번 왔다. 이미 끝난 일이다.

    await db.commit()

    try:
        payload = await client.get_payment(payment_id=order_id)
    except PortOneApiError as exc:
        if exc.error_type in _NOT_FOUND_TYPES:
            # 결제창을 띄우기만 하고 닫았다. 실패로 적으면 같은 주문으로 다시
            # 시도할 수 없게 되므로 `READY` 그대로 둔다.
            await db.commit()
            return payment
        raise

    status = str(payload.get("status") or "")
    payment = await get_order(db, order_id, lock=True)
    if payment is None:
        raise PaymentConflict(f"알 수 없는 주문번호다: {order_id}")
    if payment.status == PAYMENT_PAID:
        await db.commit()
        return payment

    if status == PAYMENT_PAID:
        actual = payment_total(payload)
        expected = int(payment.amount or 0)
        if not matches_order(payment, payload):
            # 사전등록(`pre-register`)이 막고 있어 여기까지 오면 안 되는 길이다.
            # 그래도 왔다면 받을 수 없는 돈이므로 되돌린다.
            payment.status = PAYMENT_FAILED
            payment.result_msg = "결제 금액·통화가 주문과 다르다"
            await db.commit()
            # 외부 취소 호출 동안 payment row lock/DB transaction을 잡지 않는다.
            await compensating_cancel(
                client, payment_id=order_id, reason="결제 금액 불일치"
            )
            raise PaymentAmountMismatch(
                f"order={order_id} paid={actual} {payment_currency(payload)} "
                f"expected={expected} {payment.currency}"
            )

        try:
            await finalize_paid(db, payment=payment, payload=payload, settings=settings)
            await db.commit()
        except Exception:
            await db.rollback()
            await compensating_cancel(
                client, payment_id=order_id, reason="크레딧 적립 실패"
            )
            raise
        return payment

    if status == PAYMENT_FAILED:
        payment.status = PAYMENT_FAILED
        record_result(payment, payload)
        await db.commit()
        return payment

    if status == PAYMENT_VIRTUAL_ACCOUNT_ISSUED:
        # 가상계좌를 받았고 아직 입금 전이다. 크레딧은 입금 웹훅이 `PAID` 를 알려
        # 줄 때 나간다. 여기서 주면 입금 없이 크레딧이 나간다.
        payment.status = PAYMENT_VIRTUAL_ACCOUNT_ISSUED
        payment.provider_payment_id = (
            str(payload.get("transactionId") or "") or payment.provider_payment_id
        )
        payment.pay_method = _pay_method(payload) or payment.pay_method
        record_result(payment, payload)
        await db.commit()
        return payment

    # READY·PAY_PENDING 등. 아직 결론이 나지 않았으므로 상태를 덮어쓰지 않는다.
    # 클라이언트가 잠시 뒤 다시 부르거나 웹훅이 결론을 알려 준다.
    if payment.status == PAYMENT_READY:
        record_result(payment, payload)
    await db.commit()
    return payment
