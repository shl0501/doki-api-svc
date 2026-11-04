"""구독 구매·복원과 현황. 가격은 Play Billing의 현지 금액만 화면에 표시한다."""
from dataclasses import asdict
from datetime import date, datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.routes.payments_iap import get_google_play_client, _http_error
from app.config import get_settings
from app.db.session import get_db
from app.models.credit.credit_package import CreditPackage
from app.models.credit.call_allowance import MessageAllowanceDebit
from app.models.credit.subscription import GoogleSubscription, SubscriptionPlan, SubscriptionAccount, SubscriptionTermsAcceptance
from app.models.member.member import Member
from app.models.terms.terms_document import TermsDocument
from app.services import app_settings
from app.services.credit import call_allowance
from app.services.payment.iap.errors import IapError
from app.services.payment.iap.google import GooglePlayClient, account_id_for
from app.services.payment.iap.purchase import require_purchasing_member
from app.services.payment.iap.subscriptions import sync_subscription

router = APIRouter(prefix="/api/v1/subscriptions", tags=["subscriptions"])


def sales_open() -> bool:
    """새 판매 입구(상품 목록·구매 준비)가 열려 있는가. 결제된 구독의 처리는 이 값을 보지 않는다."""
    return get_settings().subscription_allowance_enabled


@router.get("/catalog")
async def catalog(db: AsyncSession = Depends(get_db), member_id: int = Depends(get_required_member_id)):
    if not sales_open():
        return {"plans": [], "enabled": False}
    try:
        await require_purchasing_member(db, member_id)
    except IapError as exc:
        raise _http_error(exc) from exc
    rows = (await db.execute(select(SubscriptionPlan, CreditPackage).join(
        CreditPackage, CreditPackage.id == SubscriptionPlan.credit_package_id
    ).where(SubscriptionPlan.sales_enabled.is_(True)).order_by(SubscriptionPlan.daily_seconds))).all()
    return {"enabled": bool(rows), "plans": [
        {"product_id": plan.product_id, "base_plan_id": plan.base_plan_id, "title": plan.title,
         "daily_messages": plan.daily_messages, "daily_call_seconds": plan.daily_seconds,
         "monthly_credits": package.paid_credit, "reset_timezone": "Asia/Seoul"}
        for plan, package in rows],
        "message_credit_price": await app_settings.get(db, app_settings.CHAT_MESSAGE_COST),
        "call_minute_credit_price": await app_settings.get(db, app_settings.GIRLFRIEND_CALL_PER_MINUTE)}


@router.get("/me")
async def status(db: AsyncSession = Depends(get_db), member_id: int = Depends(get_required_member_id)):
    now = datetime.now(timezone.utc)
    row = await call_allowance.entitlement(db, member_id)
    snapshot = await call_allowance.view(db, member_id, now, row)
    used = await db.scalar(select(func.count()).select_from(MessageAllowanceDebit).where(
        MessageAllowanceDebit.member_id == member_id,
        MessageAllowanceDebit.usage_day == now.astimezone(call_allowance.KST).date(),
        MessageAllowanceDebit.refunded.is_(False),
    )) if snapshot.active else 0
    daily = row.daily_messages if snapshot.active else 0
    sub = await db.scalar(select(GoogleSubscription).where(GoogleSubscription.party_id == member_id,
        GoogleSubscription.superseded.is_(False)).order_by(GoogleSubscription.started_at.desc()).limit(1))
    return {**asdict(snapshot), "daily_messages": daily, "remaining_messages": max(0, daily - int(used or 0)),
            "state": sub.state if sub else None, "auto_renewing": sub.auto_renewing if sub else False}


class VerifyRequest(BaseModel):
    purchase_token: str = Field(min_length=1, max_length=8192)


class PrepareRequest(BaseModel):
    product_id: str = Field(min_length=1, max_length=64)
    terms_document_id: int = Field(gt=0)


def is_upgrade(held: SubscriptionPlan, wanted: SubscriptionPlan) -> bool:
    """매일 통화·문자가 모두 줄지 않고 하나라도 늘면 상위 플랜이다."""
    return (wanted.product_id != held.product_id
            and wanted.daily_seconds >= held.daily_seconds and wanted.daily_messages >= held.daily_messages
            and (wanted.daily_seconds, wanted.daily_messages) != (held.daily_seconds, held.daily_messages))


@router.post("/google/prepare")
async def prepare(body: PrepareRequest, db: AsyncSession = Depends(get_db), member_id: int = Depends(get_required_member_id)):
    if not sales_open():
        raise HTTPException(404, detail={"code": "SUBSCRIPTIONS_UNAVAILABLE"})
    try:
        await require_purchasing_member(db, member_id)
    except IapError as exc:
        raise _http_error(exc) from exc
    member = await db.scalar(select(Member).where(Member.id == member_id).with_for_update().execution_options(populate_existing=True))
    if member is None or member.status != "active":
        raise HTTPException(403, detail={"code": "MEMBER_REQUIRED"})
    plan = await db.get(SubscriptionPlan, body.product_id)
    if plan is None or not plan.sales_enabled:
        raise HTTPException(409, detail={"code": "SUBSCRIPTION_NOT_FOR_SALE"})
    document = await db.get(TermsDocument, body.terms_document_id)
    today = date.today()
    if document is None or document.doc_key != "subscription_terms" or document.effective_at > today or (document.retired_at is not None and document.retired_at <= today):
        raise HTTPException(409, detail={"code": "SUBSCRIPTION_TERMS_REQUIRED"})
    latest_version = await db.scalar(select(func.max(TermsDocument.version)).where(
        TermsDocument.doc_key == "subscription_terms", TermsDocument.locale == document.locale,
        TermsDocument.jurisdiction == document.jurisdiction, TermsDocument.effective_at <= today,
        or_(TermsDocument.retired_at.is_(None), TermsDocument.retired_at > today),
    ))
    if document.version != latest_version:
        raise HTTPException(409, detail={"code": "SUBSCRIPTION_TERMS_CHANGED"})
    current = await status(db=db, member_id=member_id)
    change = None
    if current["active"]:
        # 구독 중에는 상위 플랜으로 바꾸는 것만 연다(2026-11-04). 앱이 Google Play 교체 결제(즉시·전액)로
        # 새 토큰을 받고, sync 가 옛 토큰을 superseded 로 돌린 뒤 새 주문의 월 크레딧을 지급한다.
        # 하위 플랜·같은 플랜은 막는다 — 다음 결제일 교체(deferred)는 실결제 검증 전이라 열지 않는다.
        held = await db.get(SubscriptionPlan, current["plan_code"]) if current["plan_code"] else None
        if held is None or not is_upgrade(held, plan):
            raise HTTPException(409, detail={"code": "SUBSCRIPTION_ALREADY_ACTIVE"})
        change = "upgrade"
    account = await db.get(SubscriptionAccount, member_id)
    if account is None:
        db.add(SubscriptionAccount(party_id=member_id, account_id=account_id_for(member_id)))
    db.add(SubscriptionTermsAcceptance(party_id=member_id, product_id=plan.product_id, terms_document_id=document.id))
    await db.commit()
    return {"account_id": account_id_for(member_id), "product_id": body.product_id, "base_plan_id": plan.base_plan_id,
            "change": change}


@router.post("/google/verify")
async def verify(body: VerifyRequest, db: AsyncSession = Depends(get_db),
                 member_id: int = Depends(get_required_member_id), client: GooglePlayClient = Depends(get_google_play_client)):
    try:
        result = await sync_subscription(db, client, purchase_token=body.purchase_token, member_id=member_id)
    except IapError as exc:
        raise _http_error(exc) from exc
    return {**result, "subscription": await status(db=db, member_id=member_id)}
