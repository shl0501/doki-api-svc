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

## 확정은 한 곳에서, 전이는 UPDATE 한 문장으로

"결제됐다"는 소식은 네 길로 온다 — 클라이언트의 `/complete`, 포트원 웹훅, 빌링키
결제의 서버 호출, 결과를 모르는 빌링키 결제를 다시 묻는 worker. 웹훅을 뺀 셋은 조회
결과를 `settle_from_portone` 하나로 적용한다. 이들이 **같은 주문에 동시에** 들어오는 일이 실제로 있다. 그래서 확정은
`confirm_paid` 하나뿐이고, 그 안의 `→ PAID` 전이는 `orders.transition()` 의 조건부
UPDATE(compare-and-set)다. 둘이 동시에 와도 DB 가 하나만 통과시키고, 진 쪽은 아무것도
하지 않는다. "잠그고 읽어서 PAID 인지 본다"는 방식은 쓰지 않는다 — 그 읽기가 세션에
남아 있던 낡은 객체를 돌려줘 가드가 헛돈 사고가 있었다(2026-10-13, `orders.get_order`
설명 참고).

## 결제는 됐는데 적립이 실패하면

돈만 받고 크레딧을 안 준 상태다. 그대로 두지 않고 **결제를 취소한다**(보상 거래).
취소는 요청 처리 중에 직접 부르지 않고 outbox 에 적는다(`outbox.py`) — 우리가 방금
실패한 순간에 PG HTTP 한 번으로 끝내려 들면 그 호출도 실패했을 때 아무도 다시 걸지
않는다. 주문은 `CANCEL_REQUESTED` 로 남고 worker 가 PG 취소를 끝내면 `CANCELLED` 다.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models.credit.payment import (
    PAYMENT_APPROVING,
    PAYMENT_CANCEL_REQUESTED,
    PAYMENT_EXPIRED,
    PAYMENT_FAILED,
    PAYMENT_PAID,
    PAYMENT_READY,
    PAYMENT_VIRTUAL_ACCOUNT_ISSUED,
    Payment,
)
from app.models.member.member import Member
from app.services.credit import grant_credits
from app.services.payment.credit_expiry import read_purchase_expiry
from app.services.payment.outbox import (
    enqueue_compensating_cancel,
    enqueue_payment_receipt_email,
)
from app.errors import ReasonedError
from app.services.payment.errors import PaymentResultUnknown
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import (
    PortOneApiError,
    PortOneError,
    PortOneTransportError,
)
from app.services.payment.orders import CURRENCY_KRW, PROVIDER_PORTONE, get_order, transition

logger = logging.getLogger(__name__)

#: 포트원이 "그런 결제 없다"고 답하는 오류 종류. 결제창을 띄우기만 하고 닫았을 때
#: 나온다 — 실패가 아니라 **아직 아무 일도 없었다**는 뜻이라 주문을 건드리지 않는다.
_NOT_FOUND_TYPES = frozenset({"PAYMENT_NOT_FOUND"})

#: 여기서 `PAID` 로 갈 수 있는 상태. `EXPIRED` 는 결제창 기한이 지난 뒤 결제가
#: 확인된 경우다(모델 설명). `CANCEL_REQUESTED`·`CANCELLED`·`FAILED` 는 못 간다.
CLAIMABLE_STATUSES: tuple[str, ...] = (
    PAYMENT_READY,
    PAYMENT_APPROVING,
    PAYMENT_VIRTUAL_ACCOUNT_ISSUED,
    PAYMENT_EXPIRED,
)


class PaymentConflict(PortOneError):
    """이미 처리됐거나 지금 처리 중인 주문이다. 409, 옛 detail 은 문장."""

    status_code = 409
    code = "PAYMENT_CONFLICT"


class PaymentAmountMismatch(ReasonedError, PortOneError):
    """결제사가 알려 준 결제 금액이 우리가 만든 주문의 금액과 다르다. 400, 옛 detail 은
    고정 문장이고 대조 값은 `reason`(로그)에 있다."""

    status_code = 400
    code = "PAYMENT_AMOUNT_MISMATCH"
    default_message = "결제 금액이 올바르지 않습니다."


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


def result_values(payload: dict[str, Any]) -> dict[str, Any]:
    """조회·취소 응답 원문과 실패 사유를 주문 행에 남길 컬럼 값.

    원문을 통째로 남기는 이유는 대사·분쟁에서 "우리가 무엇을 받았는지"가 유일한
    근거이기 때문이다. `transition()` 의 `values` 로 넘긴다.
    """
    values: dict[str, Any] = {
        "raw_response": json.dumps(payload, ensure_ascii=False)[:65535]
    }
    code, message = _failure(payload)
    if code is not None:
        values["result_code"] = code
    if message is not None:
        values["result_msg"] = message
    return values


def record_result(payment: Payment, payload: dict[str, Any]) -> None:
    """`result_values` 를 이미 잠근 객체에 대입한다(취소 경로처럼 행을 들고 있을 때)."""
    for key, value in result_values(payload).items():
        setattr(payment, key, value)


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
    같은 숫자라도 다른 돈이다. 금액·통화는 주문을 만들 때 박힌 뒤 바뀌지 않으므로
    잠그지 않은(낡았을 수 있는) 객체로 대조해도 된다.
    """
    return payment_total(payload) == int(payment.amount or 0) and payment_currency(
        payload
    ) == (payment.currency or CURRENCY_KRW).upper()


@dataclass(frozen=True)
class Confirmation:
    """`confirm_paid` 의 결과. `applied` 가 True 면 이번 호출이 전이를 이겨 적립했다."""

    payment: Payment
    applied: bool


async def confirm_paid(
    db: AsyncSession,
    *,
    order_no: str,
    payload: dict[str, Any],
    settings: Settings,
    provider: str = PROVIDER_PORTONE,
    compensation_reference: str | None = None,
) -> Confirmation:
    """PG 가 `PAID` 라고 확인된 주문을 **한 transaction** 으로 확정·적립한다.

    호출자는 이미 (1) PG 조회가 PAID 이고 (2) 금액·통화가 주문과 같음을 확인했다.
    여기서는 전이(CAS) → 적립 → 영수증 outbox → commit 만 한다. 전이에 지면(이미 PAID
    이거나 취소 중) 아무것도 하지 않고 DB 값을 낸다. commit/rollback 은 이 함수가 한다.

    주문의 당사자에게 회원이 없으면(결제창을 연 채 탈퇴) 적립하지 않고 보상 취소를 적는다.
    적립이 실패하면 롤백하고 보상 취소를 outbox 에 적은 뒤 예외를 다시 던진다.
    `compensation_reference` 는 PG 취소에 쓸 식별자(포트원은 주문번호, PayPal 은
    capture id). 비우면 주문번호다.
    """
    now = datetime.now(timezone.utc)
    payment = await transition(
        db,
        order_no=order_no,
        to=PAYMENT_PAID,
        from_statuses=CLAIMABLE_STATUSES,
        provider_payment_id=str(payload.get("transactionId") or "") or None,
        pay_method=_pay_method(payload),
        receipt_url=str(payload.get("receiptUrl") or "")[:500] or None,
        approved_at=now,
        **result_values(payload),
    )
    if payment is None:
        await db.commit()
        current = await get_order(db, order_no, fresh=True)
        await db.commit()
        if current is None:
            raise PaymentConflict(f"알 수 없는 주문번호다: {order_no}")
        return Confirmation(current, applied=False)

    # 결제창을 연 채 탈퇴했으면 받을 회원이 없다. 적립하지 않고 PG 결제를 되돌린다.
    # 회원 행을 공유 잠금으로 읽어 탈퇴(회원 행을 먼저 잠근다)와 순서를 맞춘다 — 탈퇴가
    # 먼저면 여기서 회원이 없고, 이 확정이 먼저면 탈퇴의 소멸 기록이 이 적립까지 거둔다.
    member = await db.scalar(
        select(Member.id).where(Member.id == payment.party_id).with_for_update(read=True)
    )
    if member is None:
        await db.rollback()
        cancelled = await request_compensating_cancel(
            db,
            order_no=order_no,
            provider=provider,
            reference=compensation_reference or order_no,
            reason="탈퇴한 회원의 결제",
        )
        if cancelled is None:
            cancelled = await get_order(db, order_no, fresh=True)
            await db.commit()
        return Confirmation(cancelled, applied=False)

    try:
        # 담아 둔 값을 거치지 않는다 — 정책을 바꾼 직후의 적립이 옛 만료일로 나가면 안 된다.
        # 못 읽으면 `CreditGrantUnavailable` 이 아래 보상 취소로 간다(`credit_expiry`).
        expiry = await read_purchase_expiry(db)
        await grant_credits(
            db,
            member_id=payment.party_id,
            paid=int(payment.granted_paid_credit or 0),
            bonus=int(payment.granted_bonus_credit or 0),
            bonus_expire_days=expiry.bonus_days,
            paid_expire_months=expiry.paid_months,
            reason=f"결제 적립: {payment.goods_name or payment.order_no}",
            reference_type="payment",
            reference_id=payment.id,
            idempotency_key=f"payment:{payment.id}:grant",
        )
        await enqueue_payment_receipt_email(db, payment=payment)
        await db.commit()
    except Exception:
        await db.rollback()
        await request_compensating_cancel(
            db,
            order_no=order_no,
            provider=provider,
            reference=compensation_reference or order_no,
            reason="크레딧 적립 실패",
        )
        raise
    return Confirmation(payment, applied=True)


async def request_compensating_cancel(
    db: AsyncSession,
    *,
    order_no: str,
    provider: str,
    reference: str,
    reason: str,
) -> Payment | None:
    """PG 에서는 결제됐는데 받을 수 없는 건을 되돌리기로 **장부에 먼저 적는다**.

    주문을 `CANCEL_REQUESTED` 로 옮기고(CAS — 그 사이 다른 경로가 `PAID` 로 확정해
    크레딧을 줬다면 전이가 실패하고 **취소하지 않는다**) 같은 transaction 에 outbox
    작업을 적는다. 실제 PG 호출은 worker 가 한다. 옮긴 행을 내고, 옮기지 못했으면 None.

    롤백 직후 호출되는 것을 전제한다(세션에 미반영 변경이 없어야 한다).
    """
    payment = await transition(
        db,
        order_no=order_no,
        to=PAYMENT_CANCEL_REQUESTED,
        from_statuses=CLAIMABLE_STATUSES,
        cancel_reason=reason[:255],
    )
    if payment is None:
        await db.commit()
        logger.error(
            "payment %s 보상 취소를 적으려 했지만 상태가 이미 바뀌어 있다 — "
            "다른 경로가 확정·취소했는지 사람이 확인해야 한다 (사유: %s)",
            order_no,
            reason,
        )
        return None
    await enqueue_compensating_cancel(
        db, payment=payment, provider=provider, reference=reference, reason=reason
    )
    await db.commit()
    logger.warning(
        "payment %s 결제 후 확정 실패 — 취소를 outbox 에 적었다 (사유: %s)", order_no, reason
    )
    return payment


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

    조회 HTTP 동안 행 잠금과 DB connection 을 잡지 않는다. 먼저 존재 여부만 보고
    transaction 을 닫은 뒤 포트원에 묻고, 결과는 `transition()` 의 조건부 UPDATE 로
    적용한다 — 그래서 조회 중에 웹훅이 먼저 확정해도 여기서는 전이에 져서 끝난다.

    조회가 닿지 않으면 `PaymentResultUnknown`(502)이다. 다시 부르면 된다.
    """
    try:
        settlement = await settle_from_portone(db, client, settings, order_id=order_id)
    except PortOneTransportError as exc:
        raise PaymentResultUnknown(str(exc)) from exc
    # 결제 기록이 없으면 결제창을 띄우기만 하고 닫은 것이다. 실패로 적으면 같은 주문으로
    # 다시 시도할 수 없게 되므로 `READY` 그대로 둔다.
    return settlement.payment


@dataclass(frozen=True)
class Settlement:
    """`settle_from_portone` 의 결과. `found` 가 False 면 포트원에 그 결제 기록이 없다."""

    payment: Payment
    found: bool


async def settle_from_portone(
    db: AsyncSession,
    client: PortOneClient,
    settings: Settings,
    *,
    order_id: str,
) -> Settlement:
    """포트원 조회 결과로 주문의 상태를 정한다. 결과 확정의 입구는 이 함수 하나다.

    `/complete`·빌링키 결제·worker 가 모두 부른다. 포트원에 기록이 없으면(`PAYMENT_NOT_FOUND`)
    주문을 건드리지 않고 `found=False` 를 낸다 — 그 뜻은 부른 쪽이 안다(결제창은 아직
    결제 전, 빌링키 결제는 호출이 닿지 않음).
    """
    payment = await get_order(db, order_id)
    if payment is None:
        # 우리가 만들지 않은 주문번호다. 남의 장난이거나 다른 상점의 결제다.
        raise PaymentConflict(f"알 수 없는 주문번호다: {order_id}")

    if payment.status == PAYMENT_PAID:
        await db.commit()
        return Settlement(payment, found=True)  # 같은 알림이 두 번 왔다. 이미 끝난 일이다.

    await db.commit()

    try:
        payload = await client.get_payment(payment_id=order_id)
    except PortOneApiError as exc:
        if exc.error_type in _NOT_FOUND_TYPES:
            await db.commit()
            return Settlement(payment, found=False)
        raise

    return Settlement(
        await _apply_lookup(db, settings, payment, order_id=order_id, payload=payload),
        found=True,
    )


async def _apply_lookup(
    db: AsyncSession,
    settings: Settings,
    payment: Payment,
    *,
    order_id: str,
    payload: dict[str, Any],
) -> Payment:
    status = str(payload.get("status") or "")

    if status == PAYMENT_PAID:
        if not matches_order(payment, payload):
            # 사전등록(`pre-register`)이 막고 있어 여기까지 오면 안 되는 길이다.
            # 그래도 왔다면 받을 수 없는 돈이므로 되돌린다.
            await request_compensating_cancel(
                db,
                order_no=order_id,
                provider=PROVIDER_PORTONE,
                reference=order_id,
                reason="결제 금액 불일치",
            )
            raise PaymentAmountMismatch(
                f"order={order_id} paid={payment_total(payload)} {payment_currency(payload)} "
                f"expected={int(payment.amount or 0)} {payment.currency}"
            )
        confirmation = await confirm_paid(
            db, order_no=order_id, payload=payload, settings=settings
        )
        return confirmation.payment

    if status == PAYMENT_FAILED:
        moved = await transition(
            db,
            order_no=order_id,
            to=PAYMENT_FAILED,
            from_statuses=CLAIMABLE_STATUSES,
            **result_values(payload),
        )
        return await _settled(db, order_id, moved)

    if status == PAYMENT_VIRTUAL_ACCOUNT_ISSUED:
        # 가상계좌를 받았고 아직 입금 전이다. 크레딧은 입금 웹훅이 `PAID` 를 알려
        # 줄 때 나간다. 여기서 주면 입금 없이 크레딧이 나간다.
        moved = await transition(
            db,
            order_no=order_id,
            to=PAYMENT_VIRTUAL_ACCOUNT_ISSUED,
            from_statuses=(PAYMENT_READY, PAYMENT_EXPIRED),
            provider_payment_id=str(payload.get("transactionId") or "") or None,
            pay_method=_pay_method(payload),
            **result_values(payload),
        )
        return await _settled(db, order_id, moved)

    # READY·PAY_PENDING 등. 아직 결론이 나지 않았으므로 상태를 덮어쓰지 않는다.
    # 클라이언트가 잠시 뒤 다시 부르거나 웹훅이 결론을 알려 준다. 응답 원문만 남긴다.
    # 빌링키 결제(`APPROVING`)도 그대로 두고 다음 확인(같은 키 재요청·worker)에 맡긴다.
    pending = PAYMENT_APPROVING if payment.billing_key_id is not None else PAYMENT_READY
    moved = await transition(
        db,
        order_no=order_id,
        to=pending,
        from_statuses=(pending,),
        **result_values(payload),
    )
    return await _settled(db, order_id, moved)


async def _settled(db: AsyncSession, order_no: str, moved: Payment | None) -> Payment:
    """전이 결과를 commit 하고, 전이에 졌으면 DB 값을 다시 읽어 낸다."""
    if moved is None:
        await db.commit()
        current = await get_order(db, order_no, fresh=True)
        await db.commit()
        if current is None:
            raise PaymentConflict(f"알 수 없는 주문번호다: {order_no}")
        return current
    await db.commit()
    return moved
