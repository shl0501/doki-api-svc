"""결제 취소 — 포트원에 환불을 걸고 크레딧을 회수한다.

## 순서: 크레딧 먼저인가 환불 먼저인가

**환불을 먼저** 건다. 크레딧을 먼저 깎고 환불이 실패하면 돈은 그대로인데 크레딧만
사라져 사용자가 손해를 본다. 반대로 환불이 먼저 되고 크레딧 회수가 실패하면 회사가
손해를 보는데, 그건 로그를 보고 나중에 정리할 수 있다. 실수의 방향을 사용자가
아니라 회사 쪽으로 둔다.

## 이미 써 버린 크레딧

300개를 사서 250개를 쓴 사람을 전액 환불하면 50개만 회수된다(`ledger.revoke_credits`).
차액은 손실로 남고 경고 로그가 찍힌다. 부분취소로 쓴 만큼을 빼고 환불하는 정책은
여기서 정하지 않는다 — `cancel_amount` 를 넘기면 그만큼만 환불된다.

## 취소 후 상태는 우리가 계산한다

나이스페이는 취소 응답에 거래의 새 상태(`status`)와 남은 금액(`balanceAmt`)을
같이 줬다. 포트원의 취소 응답은 **이번 취소 건**만 알려 준다(`cancellation.totalAmount`).
그래서 "전액취소인가 부분취소인가"는 누계로 우리가 판단한다 — 응답에서 찾으려 들면
없는 필드를 읽어 항상 전액취소로 적히게 된다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models.credit.payment import (
    PAYMENT_CANCELLED,
    PAYMENT_PAID,
    PAYMENT_PARTIAL_CANCELLED,
    Payment,
)
from app.services.credit import revoke_credits
from app.services.payment.complete import PaymentConflict, record_result
from app.services.payment.errors import PaymentCancelRejected
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import PortOneApiError

logger = logging.getLogger(__name__)


def _cancellation(payload: dict[str, Any]) -> dict[str, Any]:
    node = payload.get("cancellation")
    return node if isinstance(node, dict) else {}


def _cancelled_at(payload: dict[str, Any]) -> datetime:
    raw = _cancellation(payload).get("cancelledAt")
    if not raw:
        return datetime.now(timezone.utc)
    try:
        # 포트원은 RFC 3339 를 "Z" 로 끝내는데 3.10 이하 fromisoformat 은 못 읽는다.
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc)


async def cancel_payment(
    db: AsyncSession,
    client: PortOneClient,
    settings: Settings,
    *,
    payment: Payment,
    reason: str,
    cancel_amount: int | None = None,
    actor: str | None = None,
) -> Payment:
    """`payment` 를 취소한다. `cancel_amount` 를 주면 부분취소다.

    결제되지 않은 주문은 취소할 것이 없으므로 거부한다 — 포트원에 없는 결제를
    취소하려 들면 어차피 실패하고, 그 실패가 우리 상태를 흐린다.

    `actor` 는 **관리자가 강제로 취소할 때만** 준다. 본인 취소는 None 이고, 그
    구분이 나중에 "평소 가드를 통과한 취소인가"를 가른다(`payment.cancelled_by`).
    이 함수는 가드를 보지 않는다 — 누가 취소할 수 있는지는 창구가 정한다.

    포트원이 취소를 거절하면(4xx) `PaymentCancelRejected`(400, 포트원 문장)다.
    """
    if payment.status not in (PAYMENT_PAID, PAYMENT_PARTIAL_CANCELLED):
        raise PaymentConflict(f"결제된 주문이 아니다: {payment.status}")
    if not payment.order_no:
        raise PaymentConflict("주문번호가 없어 취소할 수 없다")

    try:
        payload = await client.cancel_payment(
            payment_id=payment.order_no, reason=reason, amount=cancel_amount
        )
    except PortOneApiError as exc:
        raise PaymentCancelRejected(exc.provider_message or None) from exc

    # 이번에 취소된 금액. 응답이 알려 주면 그것을 믿고, 없으면 요청한 값을 쓴다.
    # 금액은 주문 통화의 최소 단위다(USD 면 센트) — `payment.amount` 와 같은 단위.
    node = _cancellation(payload)
    if str(node.get("status") or "") == "REQUESTED":
        # PayPal 은 환불이 비동기로 끝날 수 있다(포트원 안내). 포트원이 접수했으므로
        # 취소로 반영하고, 끝내 실패하면 콘솔·웹훅 로그로 사람이 확인한다.
        logger.warning(
            "payment %s 취소가 접수됐지만 아직 완료되지 않았다(REQUESTED)",
            payment.order_no,
        )
    this_time = int(node.get("totalAmount") or 0) or (
        cancel_amount if cancel_amount is not None else int(payment.amount or 0)
    )
    cumulative = int(payment.cancelled_amount or 0) + int(this_time)
    total = int(payment.amount or 0)

    payment.cancelled_amount = cumulative
    payment.cancelled_at = _cancelled_at(payload)
    payment.cancel_reason = (reason or "")[:255] or None
    if actor is not None:
        payment.cancelled_by = actor[:100]
    payment.status = (
        PAYMENT_CANCELLED if cumulative >= total > 0 else PAYMENT_PARTIAL_CANCELLED
    )
    record_result(payment, payload)

    # 전액취소면 적립분 전부, 부분취소면 환불 비율만큼 회수한다. 비율은 내림해
    # 회수를 보수적으로 잡는다 — 애매하면 사용자에게 유리한 쪽이다. 탈퇴한 당사자의
    # 지갑은 탈퇴 때 0 이 됐으므로 회수할 것이 없다(원장에도 적히지 않는다).
    ratio_paid, ratio_bonus = _revoke_amounts(payment, this_time)
    if ratio_paid or ratio_bonus:
        await revoke_credits(
            db,
            member_id=payment.party_id,
            paid=ratio_paid,
            bonus=ratio_bonus,
            reason=payment.cancel_reason or "결제 취소 회수",
            reference_type="payment_cancel",
            reference_id=payment.id,
        )

    await db.commit()
    logger.info(
        "payment %s cancelled status=%s cancelled_amount=%s by=%s",
        payment.order_no,
        payment.status,
        payment.cancelled_amount,
        actor or "self",
    )
    return payment


def _revoke_amounts(payment: Payment, cancelled_now: int) -> tuple[int, int]:
    """이번 취소로 회수할 (유상, 무상) 크레딧 수.

    **이번 취소분만** 본다. 누계로 계산하면 부분취소를 두 번 걸었을 때 첫 번째
    회수분을 다시 회수한다.
    """
    granted_paid = int(payment.granted_paid_credit or 0)
    granted_bonus = int(payment.granted_bonus_credit or 0)
    total_amount = int(payment.amount or 0)

    if total_amount <= 0 or cancelled_now >= total_amount:
        return granted_paid, granted_bonus

    ratio = cancelled_now / total_amount
    return int(granted_paid * ratio), int(granted_bonus * ratio)
