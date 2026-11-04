"""Google 구독 검증·갱신 원장. 조회 결과만 신뢰하며, 일회성 IAP consume 경로와 분리한다."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credit.call_allowance import MemberCallAllowance
from app.models.credit.credit_package import CreditPackage
from app.models.credit.payment import PAYMENT_PAID, PAYMENT_CANCELLED, Payment
from app.models.credit.subscription import GoogleSubscription, SubscriptionPeriod, SubscriptionPlan, SubscriptionVoidedOrder, SubscriptionAccount
from app.models.member.member import Member
from app.models.member.party import Party
from app.services.credit import grant_credits
from app.services.credit.call_allowance import aware, entitlement
from app.services.credit.ledger import revoke_payment_lots
from app.services.payment.credit_expiry import read_purchase_expiry
from app.services.payment.iap.errors import IapInvalidPurchase, IapMemberRequired, IapPurchaseAccountMismatch, IapPurchasePending, IapStoreUnavailable, IapUnknownProduct
from app.services.payment.iap.google import GooglePlayClient, account_id_for, price_from_order
from app.services.payment.iap.grant import google_token_key

logger = logging.getLogger(__name__)

ACCESS_STATES = {"SUBSCRIPTION_STATE_ACTIVE", "SUBSCRIPTION_STATE_IN_GRACE_PERIOD", "SUBSCRIPTION_STATE_CANCELED"}
KNOWN_STATES = ACCESS_STATES | {"SUBSCRIPTION_STATE_EXPIRED", "SUBSCRIPTION_STATE_PAUSED", "SUBSCRIPTION_STATE_ON_HOLD"}


def order_key(order_id: str) -> str:
    return hashlib.sha256(("google-subscription-order:" + order_id).encode()).hexdigest()


def timestamp(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None:
            raise ValueError("timezone missing")
        return result.astimezone(timezone.utc)
    except (AttributeError, TypeError, ValueError) as exc:
        raise IapInvalidPurchase("구독 유효기간을 확인하지 못했습니다.") from exc


@dataclass(frozen=True)
class Snapshot:
    product_id: str
    base_plan_id: str
    state: str
    started_at: datetime
    expires_at: datetime
    order_id: str | None
    account_id: str
    linked_token: str | None
    auto_renewing: bool
    acknowledged: bool
    environment: str


def parse_snapshot(body: dict) -> Snapshot:
    state = body.get("subscriptionState")
    if state in {"SUBSCRIPTION_STATE_PENDING", "SUBSCRIPTION_STATE_PENDING_PURCHASE_CANCELED"}:
        raise IapPurchasePending("구독 결제가 완료되지 않았습니다.")
    if state not in KNOWN_STATES:
        raise IapInvalidPurchase("지원하지 않는 구독 상태입니다.")
    # 아직 소유하지 않은 deferred replacement item은 제외한다.
    items = [item for item in body.get("lineItems", []) if isinstance(item, dict) and item.get("latestSuccessfulOrderId")]
    if len(items) != 1 or not isinstance(items[0].get("autoRenewingPlan"), dict):
        raise IapInvalidPurchase("단일 월 자동 갱신 상품만 지원합니다.")
    item = items[0]
    start, end = timestamp(body.get("startTime")), timestamp(item.get("expiryTime"))
    if end <= start:
        raise IapInvalidPurchase("구독 유효기간이 올바르지 않습니다.")
    return Snapshot(
        product_id=str(item.get("productId") or ""),
        base_plan_id=str((item.get("offerDetails") or {}).get("basePlanId") or ""),
        state=state, started_at=start, expires_at=end,
        order_id=item.get("latestSuccessfulOrderId"),
        account_id=str((body.get("externalAccountIdentifiers") or {}).get("obfuscatedExternalAccountId") or ""),
        linked_token=body.get("linkedPurchaseToken"),
        auto_renewing=item["autoRenewingPlan"].get("autoRenewEnabled") is True,
        acknowledged=body.get("acknowledgementState") == "ACKNOWLEDGEMENT_STATE_ACKNOWLEDGED",
        environment="Test" if "testPurchase" in body else "Production",
    )


async def refresh_allowance(db: AsyncSession, party_id: int, now: datetime) -> None:
    """한 회원이 가진 최신 유효 구독만 적용한다. 옛 토큰 알림이 새 혜택을 덮지 않는다."""
    member = await db.get(Member, party_id)
    if member is None or member.status != "active":
        return
    allowance = await entitlement(db, party_id, lock=True)
    candidates = (await db.execute(select(GoogleSubscription, SubscriptionPeriod).join(
        SubscriptionPeriod, SubscriptionPeriod.order_key == GoogleSubscription.latest_order_key
    ).join(Payment, Payment.id == SubscriptionPeriod.payment_id).where(
        GoogleSubscription.party_id == party_id,
        GoogleSubscription.superseded.is_(False),
        GoogleSubscription.state.in_(ACCESS_STATES),
        GoogleSubscription.started_at <= now,
        GoogleSubscription.expires_at > now,
        Payment.status == PAYMENT_PAID,
    ).order_by(GoogleSubscription.started_at.desc(), GoogleSubscription.token_key))).all()
    if not candidates:
        if allowance is not None:
            allowance.revoked_at = now
        return
    sub, period = candidates[0]
    if allowance is None:
        allowance = MemberCallAllowance(member_id=party_id)
        db.add(allowance)
    allowance.plan_code = sub.product_id
    allowance.period_reference = period.order_key
    allowance.daily_seconds, allowance.daily_messages = period.daily_seconds, period.daily_messages
    allowance.valid_from, allowance.valid_until = sub.started_at, sub.expires_at
    allowance.revoked_at = None
    await db.flush()


async def sync_subscription(db: AsyncSession, client: GooglePlayClient, *, purchase_token: str,
                            member_id: int | None = None) -> dict:
    """앱 구매/복원 또는 RTDN. 외부 조회 동안 DB 트랜잭션을 유지하지 않는다.

    구독 판매를 내리는 sales_enabled·판매 입구 스위치와 지급/회수는 별개다. 이미 결제된 상품은
    스위치와 상관없이 지급·회수한다.
    checked_at은 조회 시작 시각: 더 늦게 시작한 조회가 적용됐다면 오래된 응답은 버린다.
    """
    key = google_token_key(purchase_token)
    known = await db.get(GoogleSubscription, key)
    party_id = member_id if member_id is not None else (known.party_id if known else None)
    if member_id is not None:
        member = await db.get(Member, member_id)
        if member is None or member.status != "active":
            raise IapMemberRequired("회원 로그인 후 이용해 주세요.")
        if known is not None and known.party_id != member_id:
            raise IapPurchaseAccountMismatch("구매한 계정으로 로그인해 주세요.")
    await db.commit()
    checked_at = datetime.now(timezone.utc)
    snapshot = parse_snapshot(await client.get_subscription(purchase_token))
    if party_id is None:
        party_id = await db.scalar(select(SubscriptionAccount.party_id).where(SubscriptionAccount.account_id == snapshot.account_id))
        await db.commit()
        if party_id is None:
            return {"status": "unbound", "credits_granted": 0}
    if snapshot.account_id != account_id_for(party_id):
        # 새 구독은 모두 계정 표시를 요구한다. 토큰을 다른 재가입 계정에 넘기지 않는다.
        raise IapPurchaseAccountMismatch("구매한 계정으로 로그인해 주세요.")
    order = await client.get_order(snapshot.order_id) if snapshot.order_id else None
    if order and (order.get("orderId") != snapshot.order_id or order.get("purchaseToken") != purchase_token):
        raise IapInvalidPurchase("구독 주문 정보가 일치하지 않습니다.")
    now = datetime.now(timezone.utc)
    # 탈퇴와 같은 순서로 회원 → 당사자 → 이용권 → 지갑을 잠근다.
    member = await db.scalar(select(Member).where(Member.id == party_id).with_for_update()
                             .execution_options(populate_existing=True))
    if member_id is not None and (member is None or member.status != "active"):
        raise IapMemberRequired("회원 로그인 후 이용해 주세요.")
    await db.scalar(select(Party).where(Party.id == party_id).with_for_update())
    plan = await db.get(SubscriptionPlan, snapshot.product_id)
    if plan is None or snapshot.base_plan_id != plan.base_plan_id:
        raise IapUnknownProduct("등록되지 않은 구독 상품입니다.")
    sub = await db.scalar(select(GoogleSubscription).where(GoogleSubscription.token_key == key)
                          .with_for_update().execution_options(populate_existing=True))
    if sub is not None and sub.party_id != party_id:
        raise IapPurchaseAccountMismatch("다른 계정의 구독입니다.")
    if sub is not None and aware(sub.checked_at) > checked_at:
        await db.commit()
        return {"status": "superseded_sync", "credits_granted": 0}
    if sub is None:
        sub = GoogleSubscription(token_key=key, party_id=party_id, purchase_token=purchase_token)
        db.add(sub)
    sub.product_id, sub.state = snapshot.product_id, snapshot.state
    sub.started_at, sub.expires_at, sub.checked_at = snapshot.started_at, snapshot.expires_at, checked_at
    sub.auto_renewing, sub.acknowledged = snapshot.auto_renewing, snapshot.acknowledged
    sub.latest_order_key = order_key(snapshot.order_id) if snapshot.order_id else None
    await db.flush()
    # 동일 계정의 교체만 허용한다. 이미 교체된 옛 토큰은 어떤 알림으로도 부활하지 않는다.
    if snapshot.linked_token and snapshot.state in ACCESS_STATES:
        old = await db.get(GoogleSubscription, google_token_key(snapshot.linked_token))
        if old is not None:
            if old.party_id != party_id:
                raise IapPurchaseAccountMismatch("이전 구독의 계정이 다릅니다.")
            old.superseded = True
    await entitlement(db, party_id, lock=True)
    credits = 0
    period = await db.get(SubscriptionPeriod, sub.latest_order_key) if sub.latest_order_key else None
    voided = await db.get(SubscriptionVoidedOrder, sub.latest_order_key) if sub.latest_order_key else None
    if period is not None and period.token_key != key:
        raise IapInvalidPurchase("이미 다른 구독에 기록된 주문입니다.")
    if order and order.get("state") in {"REFUNDED", "CANCELED"}:
        await _void_order(db, key, sub.latest_order_key, now)
    elif (period is None and voided is None and order and order.get("state") == "PROCESSED"
          and member is not None and member.status == "active"):
        package = await db.get(CreditPackage, plan.credit_package_id)
        if package is None or not package.paid_credit or package.bonus_credit:
            raise IapStoreUnavailable("구독 크레딧 설정을 확인해 주세요.")
        expiry = await read_purchase_expiry(db)
        currency, amount = price_from_order(order)
        payment = Payment(party_id=party_id, credit_package_id=package.id, provider="google_play",
                          provider_payment_id="sub:" + sub.latest_order_key, status=PAYMENT_PAID,
                          currency=currency, amount=amount, pay_method="google_play",
                          goods_name=plan.title + " 월 구독", granted_paid_credit=package.paid_credit,
                          granted_bonus_credit=0, store_product_id=plan.product_id,
                          store_environment=snapshot.environment, store_order_id=snapshot.order_id,
                          approved_at=timestamp((order.get("orderHistory") or {}).get("processedEvent", {}).get("eventTime") or order.get("createTime")))
        db.add(payment)
        await db.flush()
        await grant_credits(db, member_id=party_id, paid=package.paid_credit, bonus=0,
                            paid_expire_months=expiry.paid_months,
                            reference_type="payment", reference_id=payment.id,
                            idempotency_key=f"payment:{payment.id}:grant", reason=f"구독 월 크레딧: {plan.title}")
        db.add(SubscriptionPeriod(order_key=sub.latest_order_key, token_key=key, payment_id=payment.id,
                                  daily_messages=plan.daily_messages, daily_seconds=plan.daily_seconds))
        credits = package.paid_credit
    elif period is None and voided is None and order and order.get("state") not in {"PROCESSED", "REFUNDED", "CANCELED"}:
        # 미확정/부분환불 주문을 정상 신규 구매로 취급하지 않는다.
        raise IapPurchasePending("구독 주문 상태를 확인 중입니다.")
    await db.flush()
    await refresh_allowance(db, party_id, now)
    await db.commit()
    # 커밋 이후 확인 실패는 502로 돌려 앱/RTDN이 재시도한다. 지급은 주문키로 멱등이다.
    if not snapshot.acknowledged and snapshot.state in ACCESS_STATES and not sub.superseded and member is not None and member.status == "active" and voided is None and order and order.get("state") == "PROCESSED":
        await client.acknowledge_subscription(snapshot.product_id, purchase_token)
        sub.acknowledged = True
        await db.commit()
    return {"status": "synced", "credits_granted": credits}


async def _void_order(db: AsyncSession, token_key: str, key: str, now: datetime) -> None:
    if await db.get(SubscriptionVoidedOrder, key) is None:
        db.add(SubscriptionVoidedOrder(order_key=key, token_key=token_key, created_at=now))
    period = await db.get(SubscriptionPeriod, key)
    if period is not None:
        if period.token_key != token_key:
            raise IapInvalidPurchase("환불 주문의 구독이 일치하지 않습니다.")
        payment = await db.get(Payment, period.payment_id)
        if payment.status != PAYMENT_CANCELLED:
            await revoke_payment_lots(db, member_id=payment.party_id, payment_id=payment.id)
            payment.status, payment.cancelled_at = PAYMENT_CANCELLED, now
            payment.cancel_reason = "Google Play 구독 주문 환불"


async def void_subscription_order(db: AsyncSession, *, purchase_token: str, order_id: str) -> None:
    """인증된 RTDN의 전체 환불만. 이전 달 환불이 현재 갱신 혜택을 회수하지 않는다."""
    key = google_token_key(purchase_token)
    sub = await db.get(GoogleSubscription, key)
    if sub is not None:
        await db.scalar(select(Member).where(Member.id == sub.party_id).with_for_update())
        await db.scalar(select(Party).where(Party.id == sub.party_id).with_for_update())
        await entitlement(db, sub.party_id, lock=True)
    now = datetime.now(timezone.utc)
    await _void_order(db, key, order_key(order_id), now)
    await db.flush()
    if sub is not None:
        await refresh_allowance(db, sub.party_id, now)
    await db.commit()


async def recover_voided_orders(db: AsyncSession, voided: list[dict]) -> None:
    """Google 환불 목록(`voidedpurchases.list`)으로 잃은 전체 환불 RTDN 을 회수한다.

    최신 주문만 보는 재조회는 지난 달 주문의 환불을 찾지 못한다. 목록에 있는 주문 가운데 우리가 아는
    구독 토큰의 것만 RTDN 환불 갈래와 같은 `void_subscription_order` 로 회수한다. 이미 회수한 주문은
    다시 깎지 않는다. 한 건의 실패가 뒤의 건을 막지 않는다. 호출 전에 목록 조회를 끝내 둔다.
    """
    for item in voided:
        token, order_id = item.get("purchaseToken"), item.get("orderId")
        if not isinstance(token, str) or not token or not isinstance(order_id, str) or not order_id:
            continue
        try:
            if await db.get(GoogleSubscription, google_token_key(token)) is None:
                await db.rollback()  # 단품 구매나 모르는 토큰 — 단품 환불은 이 대조의 몫이 아니다.
                continue
            await void_subscription_order(db, purchase_token=token, order_id=order_id)
        except Exception as exc:
            await db.rollback()
            # 토큰·주문 번호를 로그에 남기지 않는다.
            logger.warning("subscription.voided_recover_failed type=%s", type(exc).__name__)
