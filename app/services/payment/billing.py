"""정기결제 — 빌링키 등록·삭제와 저장된 빌링키로 거는 결제.

## 서버가 카드번호를 더는 만지지 않는다

나이스페이 때는 클라이언트가 카드번호·유효기간·비밀번호·생년월일을 **우리 서버로**
보냈고, 서버가 그것을 암호화해 나이스페이에 넘겨 빌키를 받았다. 짧은 순간이지만
평문 카드정보가 우리 프로세스 메모리와 요청 본문을 지나갔다.

포트원 V2 는 클라이언트 SDK(`requestIssueBillingKey`)가 **포트원에 직접** 카드를
넘기고 빌링키만 돌려받는다. 클라이언트는 우리에게 그 빌링키 문자열만 준다. 그래서
이 파일에는 카드번호를 받는 인자가 없고, 앞으로도 두지 않는다.

    나이스페이   앱 → 우리 서버(평문 카드) → 나이스페이 → bid
    포트원       앱 → 포트원(평문 카드) → billingKey → 우리 서버

## 그 빌링키가 정말 우리 것인가

클라이언트가 아무 문자열이나 "내 빌링키"라고 보낼 수 있다. 그래서 저장하기 전에
`GET /billing-keys/{billingKey}` 로 조회한다. 우리 상점의 빌링키가 아니면 포트원이
404 를 주고, 그 응답에서 카드 표시값(발급사·마스킹 번호)도 함께 가져온다.

조회할 때 **항상 member_id 를 함께 건다** — 남의 빌링키 id 를 찍어 보내 남의 카드로
결제하는 길을 막는다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.models.credit.billing_key import (
    BILLING_KEY_ACTIVE,
    BILLING_KEY_EXPIRED,
    BillingKey,
)
from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import (
    PAYMENT_APPROVING,
    PAYMENT_FAILED,
    PAYMENT_PAID,
    Payment,
)
from app.services.payment.complete import (
    compensating_cancel,
    finalize_paid,
    payment_total,
    record_result,
)
from app.services.payment.orders import CURRENCY_KRW, create_order, get_order
from app.services.payment.portone.client import PortOneClient
from app.services.payment.portone.errors import (
    PortOneApiError,
    PortOneError,
    PortOneTransportError,
)

logger = logging.getLogger(__name__)


class BillingKeyNotFound(PortOneError):
    """그 회원의 살아 있는 빌링키가 아니다."""


async def list_billing_keys(db: AsyncSession, member_id: int) -> list[BillingKey]:
    return list(
        await db.scalars(
            select(BillingKey)
            .where(
                BillingKey.member_id == member_id,
                BillingKey.status == BILLING_KEY_ACTIVE,
            )
            .order_by(BillingKey.id.desc())
        )
    )


async def get_billing_key(
    db: AsyncSession, *, member_id: int, billing_key_id: int
) -> BillingKey:
    row = await db.scalar(
        select(BillingKey).where(
            BillingKey.id == billing_key_id,
            BillingKey.member_id == member_id,
            BillingKey.status == BILLING_KEY_ACTIVE,
        )
    )
    if row is None:
        raise BillingKeyNotFound(f"billing key {billing_key_id} not found for member")
    return row


def _card_display(payload: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    """빌링키 조회 응답에서 (발급사 코드, 카드 이름, 마스킹 번호)를 꺼낸다.

    포트원은 결제수단을 `methods` 배열로 준다 — 카드 하나만 등록해도 배열이다.
    카드가 아닌 수단(간편결제·계좌)이 섞일 수 있으므로 카드 노드만 찾는다.
    마스킹은 포트원이 해 준 값을 그대로 쓴다. **우리가 번호를 잘라 만들지 않는다.**
    """
    methods = payload.get("methods")
    if not isinstance(methods, list):
        return None, None, None
    for method in methods:
        if not isinstance(method, dict):
            continue
        card = method.get("card")
        if not isinstance(card, dict):
            continue
        publisher = str(card.get("publisher") or card.get("issuer") or "")[:10] or None
        name = str(card.get("name") or "")[:50] or None
        number = str(card.get("number") or "")[:30] or None
        return publisher, name, number
    return None, None, None


async def register_billing_key(
    db: AsyncSession,
    client: PortOneClient,
    *,
    member_id: int,
    billing_key: str,
) -> BillingKey:
    """클라이언트 SDK 가 발급받아 온 빌링키를 확인하고 저장한다.

    이미 등록된 빌링키를 다시 보내오면 새 행을 만들지 않고 기존 행을 낸다 —
    네트워크가 끊겨 앱이 재시도하는 흔한 경우다.
    """
    existing = await db.scalar(
        select(BillingKey).where(
            BillingKey.bid == billing_key,
            BillingKey.member_id == member_id,
            BillingKey.status == BILLING_KEY_ACTIVE,
        )
    )
    if existing is not None:
        return existing

    payload = await client.get_billing_key_info(billing_key=billing_key)
    if payload.get("deletedAt"):
        raise BillingKeyNotFound("이미 삭제된 빌링키다")

    card_code, card_name, masked = _card_display(payload)
    row = BillingKey(
        member_id=member_id,
        bid=billing_key,
        card_code=card_code,
        card_name=card_name,
        masked_card_no=masked,
        status=BILLING_KEY_ACTIVE,
    )
    db.add(row)
    await db.commit()
    logger.info("billing key registered member=%s id=%s", member_id, row.id)
    return row


async def expire_billing_key(
    db: AsyncSession, client: PortOneClient, *, member_id: int, billing_key_id: int
) -> None:
    """빌링키를 포트원과 우리 쪽에서 함께 없앤다.

    포트원 쪽 삭제가 실패해도 **우리 쪽은 지운다**. 사용자가 "결제수단 삭제"를
    눌렀는데 남아 있는 것보다는, 포트원에 고아 빌링키가 남는 편이 낫다 — 우리가
    빌링키를 버리면 그것으로 결제할 방법이 없다.
    """
    row = await get_billing_key(db, member_id=member_id, billing_key_id=billing_key_id)
    try:
        await client.delete_billing_key(billing_key=row.bid, reason="사용자 삭제 요청")
    except PortOneError:
        logger.exception(
            "portone billing key delete failed — 로컬에서는 지운다 (id=%s)", row.id
        )

    row.status = BILLING_KEY_EXPIRED
    row.expired_at = datetime.now(timezone.utc)
    await db.commit()


async def charge_with_billing_key(
    db: AsyncSession,
    client: PortOneClient,
    settings: Settings,
    *,
    member_id: int,
    billing_key_id: int,
    package: CreditPackage,
    customer_email: str | None = None,
) -> Payment:
    """저장된 빌링키로 패키지를 결제하고 크레딧을 적립한다.

    **이 레포에서 서버 호출이 돈을 움직이는 유일한 경로다.** 그래서 일반 결제에는
    없는 `APPROVING` 단계가 여기에만 있다.

    주문 행을 만들고 `APPROVING` 으로 **먼저 커밋한다.** 결제 호출은 길면 30초이고,
    그 사이 프로세스가 죽으면 카드에서는 돈이 빠졌는데 우리 DB 에는 아무 흔적이
    없다. `APPROVING` 을 남겨 두면 웹훅이 뒤늦게 구해 낼 수 있다(`webhook.py`).
    """
    key = await get_billing_key(db, member_id=member_id, billing_key_id=billing_key_id)
    payment = await create_order(
        db, member_id=member_id, package=package, billing_key_id=key.id
    )
    payment.status = PAYMENT_APPROVING
    await db.commit()

    order_id = payment.order_no or ""
    try:
        payload = await client.pay_with_billing_key(
            payment_id=order_id,
            billing_key=key.bid,
            order_name=payment.goods_name or "크레딧",
            amount=int(payment.amount or 0),
            currency=payment.currency or CURRENCY_KRW,
            customer_id=str(member_id),
            customer_email=customer_email,
        )
    except PortOneApiError as exc:
        payment.status = PAYMENT_FAILED
        payment.result_code = exc.error_type[:50]
        payment.result_msg = exc.message[:255]
        record_result(payment, exc.payload)
        await db.commit()
        return payment
    except PortOneTransportError:
        # 결제됐는지 모른다. `APPROVING` 인 채로 둔다 — 웹훅이나 결제조회가 정리한다.
        # 여기서 FAILED 로 적으면 돈은 빠졌는데 실패로 남는 최악이 된다.
        logger.exception("payment %s 빌링키 결제 응답을 받지 못했다", order_id)
        raise

    # 빌링키 결제 응답에는 **상태도 금액도 없다.** `{"payment": {"pgTxId", "paidAt"}}`
    # 가 전부다 — 실패는 4xx 로 오므로 200 이 곧 "결제됨"이다.
    #
    # 그래서 확정에 필요한 값(transactionId·금액·영수증)은 조회로 따로 가져온다.
    # 왕복이 한 번 더 들지만, 응답에 없는 필드를 상상해서 채우는 것보다 낫다.
    logger.info(
        "portone billing-key pay accepted order=%s pgTxId=%s",
        order_id,
        (payload.get("payment") or {}).get("pgTxId") if isinstance(payload.get("payment"), dict) else None,
    )
    detail = await client.get_payment(payment_id=order_id)
    status = str(detail.get("status") or "")

    if status != PAYMENT_PAID:
        # 200 을 받았는데 조회는 PAID 가 아니다. 승인 직후의 반영 지연일 수 있으므로
        # 실패로 단정하지 않고 `APPROVING` 으로 둔다 — 웹훅이 결론을 알려 준다.
        logger.warning(
            "payment %s 빌링키 결제는 200 인데 조회 상태가 %s 다 — APPROVING 으로 둔다",
            order_id,
            status or "(없음)",
        )
        record_result(payment, detail)
        await db.commit()
        return payment

    actual = payment_total(detail)
    expected = int(payment.amount or 0)
    if actual and actual != expected:
        await compensating_cancel(client, payment_id=order_id, reason="결제 금액 불일치")
        payment.status = PAYMENT_FAILED
        payment.result_msg = "결제 금액이 주문 금액과 다르다"
        await db.commit()
        return payment

    try:
        locked = await get_order(db, order_id, lock=True)
        if locked is None:
            raise RuntimeError(f"payment disappeared: {order_id}")
        await finalize_paid(db, payment=locked, payload=detail, settings=settings)
        await db.commit()
    except Exception:
        await db.rollback()
        await compensating_cancel(client, payment_id=order_id, reason="크레딧 적립 실패")
        raise
    return locked
