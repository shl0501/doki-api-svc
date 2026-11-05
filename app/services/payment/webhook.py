"""포트원 웹훅 수신 — 결제 결과를 놓쳤을 때의 안전망.

## 이게 없으면 무엇이 깨지나

두 구멍을 막는다.

1. 빌링키 결제가 응답도 조회도 못 받고 끊기면 주문은 `APPROVING` 으로 남는다. 카드에서는
   돈이 빠졌는데 크레딧이 없는 상태일 수 있다. 같은 키 재요청이나 worker 의 조회
   (`billing.settle_stale_charge`)도 이 주문을 정하지만, 웹훅이 가장 먼저 알려 준다.
2. 결제창을 닫은 뒤 앱이 죽거나 네트워크가 끊겨 `/{order_id}/complete` 를 못 부르면
   주문은 `READY` 로 남는다. 이쪽도 돈만 빠진 상태다.

결제창 쪽은 웹훅이 그 사실을 뒤늦게 알려 주는 유일한 경로다. 그래서 이 핸들러는 "이미 아는
소식 확인"이 아니라 **적립까지 할 수 있어야 한다**.

## 본문을 믿지 않는다

포트원 웹훅 본문에는 식별자만 들어 있다.

    {"type": "Transaction.Paid", "timestamp": ..., "data": {"paymentId", "storeId", "transactionId"}}

금액도 상태도 없다. 그래서 서명을 검증한 뒤에도 **금액은 결제 조회로 다시 읽는다**.
서명은 "포트원이 보낸 것이 맞다"만 보장하고, 얼마짜리인지는 보장하지 않는다.

## 두 번 오는 것을 전제로 만든다

포트원은 우리가 2xx 를 돌려줄 때까지 다시 보내고, 관리자콘솔에서 손으로 재전송할
수도 있다. 그래서 방벽을 둘 둔다.

    payment_webhook (tid, status) 유일 제약   같은 통지의 재삽입을 DB 가 막는다
    confirm_paid 의 조건부 UPDATE 전이        혹시 뚫려도 두 번 적립되지 않는다

확정은 `/complete` 와 같은 `confirm_paid` 를 부른다. 둘이 동시에 같은 주문에 오면
전이(compare-and-set)에 이긴 쪽만 적립하고 진 쪽은 아무것도 하지 않는다.

여기서 `tid` 는 `transactionId`, `status` 는 웹훅 `type` 이다. 재전송은 같은
transactionId·type 으로 오므로 자동 재시도와 손으로 누른 재전송이 함께 걸린다.

## 응답 규약(ADR-0035 X10 콜백 규칙)

서명을 통과하지 못한 통지(시크릿 없음 포함)는 라우트 의존성이 401 로 돌려보내고 행을 남기지
않는다(ADR-0035 X8 — 콜백은 경로별 서명을 한 의존성으로 확인한다). 서명을 통과한 통지는
먼저 `payment_webhook` 에 남긴다. 그 뒤 실패는 둘로 가른다.

- 다시 받아도 결과가 같은 실패(모르는 주문·금액 불일치·조회 상태 불일치·확정할 수 없는
  주문·paymentId 없음)는 `unprocessed_callback` 행으로 남기고 200 이다.
- 다시 받으면 결과가 달라질 수 있는 실패(결제 조회 실패·DB 오류)는 5xx 로 돌려 재전송을
  받는다.

처리가 끝나면(적립·기록·「처리 못 한 알림」) `processed_at` 을 채운다. 재전송이 같은
(tid, status) 로 와도 `processed_at` 이 비어 있으면(앞선 수신이 실패로 끝남) 다시 처리한다.
본문 모양이 틀려 식별자를 못 읽는 통지는 기록 없이 200 으로 버린다.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models.credit.payment import PAYMENT_CANCEL_REQUESTED, PAYMENT_PAID
from app.models.credit.payment_webhook import PaymentWebhook
from app.services.payment.complete import (
    confirm_paid,
    matches_order,
    payment_currency,
    payment_total,
)
from app.services.payment.errors import (
    WebhookAmountMismatch,
    WebhookOrderNotClaimable,
    WebhookOrderUnknown,
    WebhookPaymentIdMissing,
    WebhookStatusMismatch,
)
from app.services.payment.orders import get_order
from app.services.payment.portone import webhook_signature
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import (
    PortOneError,
    PortOneWebhookVerificationError,
)
from app.services.payment.unprocessed_callback import SOURCE_PORTONE, run_callback

logger = logging.getLogger(__name__)

#: 결제가 확정됐다는 통지. 이것만 적립으로 이어진다.
WEBHOOK_PAID = "Transaction.Paid"
#: 취소 통지. 우리가 건 취소는 이미 반영돼 있으므로 기록만 한다(아래 설명).
WEBHOOK_CANCELLED = "Transaction.Cancelled"
WEBHOOK_PARTIAL_CANCELLED = "Transaction.PartialCancelled"


def verify_webhook(settings: Settings, *, body: bytes, headers: Mapping[str, str]) -> None:
    """서명을 검증한다. 시크릿이 없거나 서명이 틀리면 `PortOneWebhookVerificationError`.

    `body` 는 **파싱하기 전의 원문 바이트**여야 한다. 파싱한 dict 를 다시 직렬화하면
    공백·키 순서가 달라져 서명이 100% 어긋난다. 시크릿이 없으면 닫는다 — 통과시키면
    누구나 "결제 완료"를 밀어 넣을 수 있다.
    """
    secret = settings.portone_webhook_secret.strip()
    try:
        if not secret:
            raise PortOneWebhookVerificationError("PORTONE_WEBHOOK_SECRET 이 없어 검증할 수 없다")
        webhook_signature.verify(secret, body=body, headers=headers)
    except PortOneWebhookVerificationError as exc:
        logger.warning("portone webhook 서명 검증 실패: %s", exc)
        raise


async def handle_webhook(
    db: AsyncSession,
    settings: Settings,
    client: PortOneClient,
    *,
    body: bytes,
) -> str:
    """서명을 통과한 웹훅 한 건을 처리하고 무슨 일을 했는지 한 단어로 낸다(로그·테스트용).

    서명 검증은 라우트 의존성(`verify_webhook`)이 이 함수보다 먼저 한다. 그래서 여기서
    남기는 `payment_webhook` 행은 모두 검증된 통지다.
    """
    try:
        payload = json.loads(body)
    except ValueError:
        logger.warning("portone webhook with non-JSON body")
        return "ignored"
    if not isinstance(payload, dict):
        return "ignored"

    event_type = str(payload.get("type") or "")
    data = payload.get("data")
    data = data if isinstance(data, dict) else {}
    payment_id = str(data.get("paymentId") or "")
    transaction_id = str(data.get("transactionId") or "")

    if not event_type or not transaction_id:
        logger.warning("portone webhook without type/transactionId: %s", event_type)
        return "ignored"

    event = await _receive(
        db,
        PaymentWebhook(
            tid=transaction_id,
            order_id=payment_id or None,
            status=event_type,
            payload=body.decode("utf-8", "replace")[:65535],
            verified=True,
            applied=False,
        ),
    )
    if event is None:
        return "duplicate"

    event_id = event.id
    outcome = await run_callback(
        db,
        lambda: _apply(db, settings, client, event_id, event_type, payment_id, transaction_id),
        source=SOURCE_PORTONE,
        external_id=transaction_id,
        event_type=event_type,
        payload=body.decode("utf-8", "replace"),
    )
    # 끝까지 왔다 — 적립했든 기록만 했든 「처리 못 한 알림」으로 남겼든 처리는 끝났다.
    await db.execute(
        update(PaymentWebhook).where(PaymentWebhook.id == event_id).values(processed_at=func.now())
    )
    await db.commit()
    return str(outcome)


async def _receive(db: AsyncSession, event: PaymentWebhook) -> PaymentWebhook | None:
    """수신을 남기고 확정한다. 이미 처리가 끝난 (tid, status) 면 None.

    앞선 수신이 실패로 끝나(`processed_at` 비어 있음) 같은 통지가 다시 왔으면 그 행을
    돌려준다 — 다시 처리한다.
    """
    try:
        # `db.add` 를 SAVEPOINT **안에서** 한다. 밖에서 add 하면 `begin_nested()` 가
        # 진입하며 autoflush 를 돌려 INSERT 가 SAVEPOINT 밖에서 터지고, 세션 전체가
        # 롤백 대기 상태가 된다(뒤이은 commit 이 전부 실패한다).
        async with db.begin_nested():
            db.add(event)
            await db.flush()
    except IntegrityError:
        existing = await db.scalar(
            select(PaymentWebhook).where(
                PaymentWebhook.tid == event.tid, PaymentWebhook.status == event.status
            )
        )
        if existing is None or existing.processed_at is not None:
            logger.info("portone webhook duplicate tid=%s type=%s", event.tid, event.status)
            await db.commit()
            return None
        logger.info(
            "portone webhook redelivered before processing finished tid=%s type=%s",
            event.tid,
            event.status,
        )
        event = existing
    # 받았다는 기록은 뒤에서 무슨 일이 나든 남아야 한다. 확정은 자기 transaction 을
    # 따로 쓰므로(실패하면 롤백한다) 여기서 먼저 commit 한다.
    await db.commit()
    return event


async def _apply(
    db: AsyncSession,
    settings: Settings,
    client: PortOneClient,
    event_id: int,
    event_type: str,
    payment_id: str,
    transaction_id: str,
) -> str:
    """검증을 통과한 통지 한 건을 반영한다. 다시 받아도 같은 실패는 4xx `DomainError` 로 낸다."""
    if event_type in (WEBHOOK_CANCELLED, WEBHOOK_PARTIAL_CANCELLED):
        # 우리가 건 취소는 `cancel.py` 가 이미 반영했다. 여기서 상태를 덮어쓰면
        # 크레딧 회수 없이 상태만 바뀔 수 있다.
        #
        # 다만 **관리자콘솔에서 사람이 직접 환불**하면 우리는 그 사실을 모른 채
        # 크레딧이 남는다. 자동으로 회수하면 우리가 건 취소와 겹쳐 두 번 깎이므로,
        # 여기서는 눈에 띄게 로그만 남기고 사람이 정리하게 둔다.
        await _warn_if_external_cancel(db, payment_id, event_type)
        await db.commit()
        return "recorded"

    if event_type != WEBHOOK_PAID:
        # Ready·PayPending·VirtualAccountIssued·Dispute* 등. 기록만 남긴다.
        return "recorded"

    if not payment_id:
        logger.error("portone paid webhook without paymentId tid=%s", transaction_id)
        raise WebhookPaymentIdMissing()

    # 본문에는 금액이 없다. 조회로 읽어 우리 주문과 대조한다. 조회 실패는 그대로 올라가
    # 5xx 가 된다 — 재전송 때 다시 조회한다.
    try:
        detail = await client.get_payment(payment_id=payment_id)
    except PortOneError:
        logger.exception("portone webhook 결제 조회 실패 paymentId=%s", payment_id)
        raise

    # 금액·통화 대조만 한다 — 주문 생성 뒤 바뀌지 않는 값이라 잠그지 않는다. 상태는
    # 여기서 보지 않는다. 상태 판단은 `confirm_paid` 의 전이가 DB 안에서 한다.
    payment = await get_order(db, payment_id)
    await db.commit()
    if payment is None:
        logger.error("portone webhook for unknown order=%s tid=%s", payment_id, transaction_id)
        raise WebhookOrderUnknown()

    status = str(detail.get("status") or "")
    if status != PAYMENT_PAID:
        # 통지는 Paid 인데 조회는 아니다. 뒤이어 취소된 건일 수 있다 — 적립하지 않는다.
        logger.warning(
            "portone paid webhook 이지만 조회 상태가 %s 다 order=%s", status, payment_id
        )
        raise WebhookStatusMismatch(f"결제 조회 상태가 {status} 입니다.")

    if not matches_order(payment, detail):
        logger.error(
            "portone webhook amount mismatch order=%s ours=%s %s theirs=%s %s",
            payment_id,
            payment.amount,
            payment.currency,
            payment_total(detail),
            payment_currency(detail),
        )
        raise WebhookAmountMismatch()

    confirmation = await confirm_paid(db, order_no=payment_id, payload=detail, settings=settings)
    if confirmation.applied:
        await db.execute(
            update(PaymentWebhook).where(PaymentWebhook.id == event_id).values(applied=True)
        )
        await db.commit()
        # 웹훅과 `/complete` 는 늘 거의 동시에 오고 어느 쪽이 이기든 정상이다(2026-10-13
        # dev 실측 1ms 차). 경고가 아니라 어느 경로가 확정했는지의 기록이다.
        logger.info("payment %s 를 웹훅이 먼저 확정했다", payment_id)
        return "applied"
    if confirmation.payment.status == PAYMENT_PAID:
        return "already-paid"
    logger.error(
        "portone paid webhook 인데 주문이 %s 다 — 확정할 수 없다 order=%s",
        confirmation.payment.status,
        payment_id,
    )
    raise WebhookOrderNotClaimable(f"주문 상태가 {confirmation.payment.status} 입니다.")


async def _warn_if_external_cancel(
    db: AsyncSession, payment_id: str, event_type: str
) -> None:
    """우리가 취소한 적 없는 건에 취소 통지가 오면 크게 남긴다."""
    if not payment_id:
        return
    payment = await get_order(db, payment_id, fresh=True)
    if payment is None:
        return
    if payment.status == PAYMENT_CANCEL_REQUESTED:
        # 우리가 보상 취소를 걸어 둔 건이다. worker 가 PG 응답을 받으면 CANCELLED 로
        # 적는다 — 통지가 그보다 먼저 와도 외부 환불이 아니다.
        return
    if not payment.cancelled_at:
        logger.error(
            "payment %s 에 %s 통지가 왔는데 우리 기록에는 취소가 없다 — "
            "콘솔에서 환불된 건일 수 있다. 크레딧 회수를 사람이 확인해야 한다",
            payment_id,
            event_type,
        )
