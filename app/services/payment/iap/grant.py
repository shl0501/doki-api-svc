"""검증을 통과한 스토어 거래를 `payment` 행으로 남기고 크레딧을 준다 / 환불되면 회수한다.

## 왜 `payment` 표를 넓혔나

회수(`revoke_credits` + `reference_type="payment_cancel"`), 결제 내역의 유효기간
(`reference_type="payment"` → lot), 정산 쿼리가 이미 `payment` 를 본다. 새 표를 만들면 그
셋을 모두 두 표로 갈라야 한다. 포트원과 다른 점은 셋뿐이다.

- `order_no` 는 **비워 둔다.** 포트원 경로(`/payments/{order_id}/complete·cancel`, 관리자
  강제 취소, 웹훅)는 `order_no` 로만 행을 찾으므로 스토어 거래에 닿지 않는다. 스토어
  결제의 환불은 스토어만 할 수 있다.
- 멱등 키는 `(provider, provider_payment_id)` 유일 제약이다. 애플은 `transactionId`,
  구글은 `purchaseToken` 의 SHA-256(토큰은 길이 상한이 문서화돼 있지 않다).
- 금액·통화는 스토어가 알려 준 값만 적는다. 애플은 거래에 `price`(밀리 단위)·`currency` 를
  싣고, 구글은 구매 조회에 없어 주문 조회(`orders.get`)의 `total` 을 쓴다(`google.py`).
  조회하지 못하면 비워 둔다. 지어내지 않는다.

## 동시에 두 번 오면

앱은 결제 직후와 다음 실행 때(미완료 거래 재전송) 같은 거래를 보낼 수 있다. 둘이 겹치면
나중 INSERT 가 유일 제약에 걸리고, 롤백한 뒤 이미 있는 행으로 답한다(`already_granted`).
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credit.payment import PAYMENT_CANCELLED, PAYMENT_PAID, Payment
from app.models.member.party import Party
from app.services.credit import get_balance, grant_credits, revoke_credits
from app.services.payment.credit_expiry import (
    CreditGrantUnavailable,
    PurchaseExpiry,
    read_purchase_expiry,
)
from app.services.payment.iap.catalog import package_for_product
from app.services.payment.iap.errors import (
    IapCreditGrantUnavailable,
    IapPurchaseOwnedByOther,
    IapPurchaseRevoked,
    IapUnknownProduct,
)
from app.services.payment.orders import goods_name_for

logger = logging.getLogger(__name__)

PROVIDER_APPLE = "apple"
PROVIDER_GOOGLE = "google_play"

GRANTED = "granted"
ALREADY_GRANTED = "already_granted"


def google_token_key(purchase_token: str) -> str:
    """구글 구매 토큰을 멱등 키로. 토큰 원문은 `raw_response` 에 남는다."""
    return hashlib.sha256(purchase_token.encode()).hexdigest()


@dataclass(frozen=True)
class StorePurchase:
    """검증이 끝난 스토어 거래 하나. 스토어마다 다른 모양을 여기로 모은다."""

    provider: str
    platform: str
    #: `payment.provider_payment_id` 에 들어갈 멱등 키.
    transaction_key: str
    product_id: str
    environment: str
    order_id: str | None = None
    currency: str | None = None
    amount: Decimal | None = None
    quantity: int = 1
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GrantResult:
    status: str
    credits_granted: int
    balance: int


async def _find(db: AsyncSession, provider: str, key: str, *, lock: bool = False) -> Payment | None:
    stmt = select(Payment).where(
        Payment.provider == provider, Payment.provider_payment_id == key
    )
    if lock:
        stmt = stmt.with_for_update()
    return await db.scalar(stmt)


def _granted(payment: Payment) -> int:
    return int(payment.granted_paid_credit or 0) + int(payment.granted_bonus_credit or 0)


async def _existing_result(
    db: AsyncSession, payment: Payment, *, member_id: int
) -> GrantResult:
    if payment.status == PAYMENT_CANCELLED:
        raise IapPurchaseRevoked("환불되었거나 취소된 구매입니다.")
    if payment.party_id != member_id:
        # 다른 회원이거나, 탈퇴한 계정이 이미 받은 거래다(결제 기록은 그 당사자에 남는다).
        logger.warning(
            "iap transaction %s/%s replayed by member=%s (owner party=%s)",
            payment.provider,
            payment.provider_payment_id,
            member_id,
            payment.party_id,
        )
        raise IapPurchaseOwnedByOther("다른 계정에서 이미 사용된 구매입니다.")
    total, _paid, _free = await get_balance(db, member_id)
    await db.commit()
    return GrantResult(ALREADY_GRANTED, _granted(payment), total)


async def existing_grant(
    db: AsyncSession, *, provider: str, transaction_key: str, member_id: int
) -> GrantResult | None:
    """이미 기록된 거래면 그 결과(`already_granted` 또는 409 예외), 처음이면 None.

    구글은 스토어에 묻기 **전에** 이것부터 본다. 앱은 소비 전까지 같은 토큰을 다시 보낸다.
    """
    existing = await _find(db, provider, transaction_key)
    if existing is None:
        return None
    return await _existing_result(db, existing, member_id=member_id)


async def grant_store_purchase(
    db: AsyncSession, *, member_id: int, purchase: StorePurchase
) -> GrantResult:
    """거래 하나를 지급한다. 같은 거래는 몇 번을 보내도 한 번만 준다. 커밋까지 한다."""
    existing = await _find(db, purchase.provider, purchase.transaction_key)
    if existing is not None:
        return await _existing_result(db, existing, member_id=member_id)

    package = await package_for_product(db, purchase.platform, purchase.product_id)
    if package is None:
        logger.error(
            "iap product %s/%s is not mapped to a credit package — 스토어는 결제됐다",
            purchase.platform,
            purchase.product_id,
        )
        raise IapUnknownProduct("판매하지 않는 상품입니다.")

    if purchase.provider == PROVIDER_APPLE:
        # App Review 3.1.1: Apple 인앱으로 구매한 크레딧은 만료시키지 않는다.
        # 구매 패키지에 포함된 bonus도 같은 거래로 얻은 크레딧이다.
        expiry = PurchaseExpiry(bonus_days=0, paid_months=0)
    else:
        try:
            expiry = await read_purchase_expiry(db)
        except CreditGrantUnavailable as exc:
            # 지급 행을 남기지 않는다. 소비되지 않은 구매는 설정이 돌아온 뒤 재전송으로 지급된다.
            raise IapCreditGrantUnavailable(exc.message) from exc

    quantity = max(1, int(purchase.quantity or 1))
    paid = int(package.paid_credit or 0) * quantity
    bonus = int(package.bonus_credit or 0) * quantity
    payment = Payment(
        party_id=member_id,
        credit_package_id=package.id,
        order_no=None,
        provider=purchase.provider,
        provider_payment_id=purchase.transaction_key,
        status=PAYMENT_PAID,
        currency=purchase.currency,
        amount=purchase.amount,
        pay_method=purchase.provider,
        goods_name=goods_name_for(package) if quantity == 1 else f"{goods_name_for(package)} x{quantity}",
        granted_paid_credit=paid,
        granted_bonus_credit=bonus,
        store_product_id=purchase.product_id[:255],
        store_environment=purchase.environment[:20],
        store_order_id=(purchase.order_id or "")[:255] or None,
        raw_response=json.dumps(purchase.raw, ensure_ascii=False, default=str)[:65535],
        approved_at=datetime.now(timezone.utc),
    )
    db.add(payment)
    try:
        await db.flush()
    except IntegrityError:
        # 같은 거래가 동시에 들어왔다. 먼저 커밋한 쪽이 지급했다.
        await db.rollback()
        existing = await _find(db, purchase.provider, purchase.transaction_key)
        if existing is None:
            raise
        return await _existing_result(db, existing, member_id=member_id)

    await grant_credits(
        db,
        member_id=member_id,
        paid=paid,
        bonus=bonus,
        bonus_expire_days=expiry.bonus_days,
        paid_expire_months=expiry.paid_months,
        reason=f"인앱 결제 적립: {payment.goods_name}",
        reference_type="payment",
        reference_id=payment.id,
        idempotency_key=f"payment:{payment.id}:grant",
    )
    await db.flush()
    total, _paid, _free = await get_balance(db, member_id)
    await db.commit()
    logger.info(
        "iap granted provider=%s env=%s product=%s member=%s credits=%s",
        purchase.provider,
        purchase.environment,
        purchase.product_id,
        member_id,
        paid + bonus,
    )
    return GrantResult(GRANTED, paid + bonus, total)


async def revoke_store_purchase(
    db: AsyncSession,
    *,
    provider: str,
    transaction_key: str,
    reason: str,
    tombstone: StorePurchase | None = None,
) -> str:
    """환불·취소된 거래의 크레딧을 회수한다. 커밋까지 한다.

    회수는 포트원 결제 취소와 같은 원장 경로(`revoke_credits`, `payment_cancel`)를 탄다 —
    이미 쓴 크레딧은 회수되지 않고 잔액은 0 에서 멈춘다(경고 로그).

    지급한 적 없는 거래의 환불이 먼저 오면(앱이 지급 요청 전에 죽었다), `tombstone` 이
    있으면 **취소된 행을 미리 남긴다.** 나중에 같은 거래로 지급을 요청해도 409 다. 누가 샀는지
    모르는 거래이므로 회원 없는 거래 당사자를 새로 만들어 그 몫으로 둔다.
    """
    payment = await _find(db, provider, transaction_key, lock=True)
    if payment is None:
        if tombstone is not None:
            package = await package_for_product(db, tombstone.platform, tombstone.product_id)
            if package is not None:
                buyer = Party()
                db.add(buyer)
                await db.flush()
                db.add(
                    Payment(
                        party_id=buyer.id,
                        credit_package_id=package.id,
                        provider=provider,
                        provider_payment_id=transaction_key,
                        status=PAYMENT_CANCELLED,
                        currency=tombstone.currency,
                        amount=tombstone.amount,
                        pay_method=provider,
                        goods_name=goods_name_for(package),
                        granted_paid_credit=0,
                        granted_bonus_credit=0,
                        store_product_id=tombstone.product_id[:255],
                        store_environment=tombstone.environment[:20],
                        store_order_id=(tombstone.order_id or "")[:255] or None,
                        cancel_reason=reason[:255],
                        cancelled_at=datetime.now(timezone.utc),
                        raw_response=json.dumps(tombstone.raw, ensure_ascii=False, default=str)[:65535],
                    )
                )
                try:
                    await db.commit()
                except IntegrityError:
                    await db.rollback()
                    return await revoke_store_purchase(
                        db, provider=provider, transaction_key=transaction_key, reason=reason
                    )
                logger.warning(
                    "iap refund before grant provider=%s key=%s — 지급을 막아 두었다",
                    provider,
                    transaction_key,
                )
                return "blocked"
        await db.commit()
        logger.warning("iap refund for unknown transaction provider=%s key=%s", provider, transaction_key)
        return "unknown"

    if payment.status == PAYMENT_CANCELLED:
        await db.commit()
        return "already_revoked"

    payment.status = PAYMENT_CANCELLED
    payment.cancelled_at = datetime.now(timezone.utc)
    payment.cancelled_amount = int(payment.amount) if payment.amount is not None else None
    payment.cancel_reason = reason[:255]
    # 탈퇴한 당사자의 지갑은 탈퇴 때 0 이 됐으므로 회수할 것이 없다(원장에도 적히지 않는다).
    await revoke_credits(
        db,
        member_id=payment.party_id,
        paid=int(payment.granted_paid_credit or 0),
        bonus=int(payment.granted_bonus_credit or 0),
        reason=payment.cancel_reason,
        reference_type="payment_cancel",
        reference_id=payment.id,
    )
    await db.commit()
    logger.info(
        "iap revoked provider=%s key=%s party=%s", provider, transaction_key, payment.party_id
    )
    return "revoked"
