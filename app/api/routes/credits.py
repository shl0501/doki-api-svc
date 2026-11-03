from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.credit import (
    AttendanceCheckInResponse,
    AttendanceStatusResponse,
    FeedbackStatusResponse,
    FeedbackSubmitRequest,
    FeedbackSubmitResponse,
    BalanceResponse,
    PackageItem,
    PackageListResponse,
    PaymentListResponse,
    PaymentRow,
)
from app.config import Settings, get_settings
from app.db.session import get_db
from app.services.credit import (
    granted_lot_expiries,
    list_offer_packages,
    list_packages,
    list_payments,
    settle_expired_credits,
)
from app.services.credit import attendance, feedback, get_balance
from app.services.credit.offers import is_known_offer, is_offer_open
from app.services.member import guest_limits
from app.services.pricing import viewer_pays_nothing
from app.services.payment.iap.catalog import product_ids_for, store_platform
from app.services.payment.orders import CURRENCY_KRW
from app.services.payment.region import (
    RegionalPricing,
    payment_available,
    regional_pricing,
    to_display,
    viewer_country,
)

router = APIRouter(prefix="/api/v1", tags=["credits"])


@router.get("/members/me/credits", response_model=BalanceResponse)
async def credits_balance(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    wallet, _ = await settle_expired_credits(
        db, member_id=member_id, create_wallet=False
    )
    if wallet is None:
        return BalanceResponse(balance=0, paid_credit=0, free_credit=0)
    await db.commit()
    return BalanceResponse(
        balance=wallet.total_credit,
        paid_credit=wallet.paid_credit,
        free_credit=wallet.free_credit,
    )


async def _require_member(db: AsyncSession, member_id: int) -> None:
    """출석은 가입한 회원만. 게스트는 403 `GUEST_NOT_ALLOWED`."""
    if await guest_limits.is_guest(db, member_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail={"code": "GUEST_NOT_ALLOWED"}
        )


@router.get("/members/me/attendance", response_model=AttendanceStatusResponse)
async def attendance_status(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """MY 탭 출석 카드. 꺼져 있으면 `enabled: false`(앱은 카드를 숨긴다)."""
    await _require_member(db, member_id)
    view = await attendance.read_status(db, member_id=member_id)
    balance, _paid, _free = await get_balance(db, member_id)
    return AttendanceStatusResponse(
        enabled=view.enabled,
        rewards=list(view.rewards),
        checked_today=view.checked_today,
        today_day=view.today_day,
        today_reward=view.today_reward,
        streak=view.streak,
        credit_balance=balance,
    )


@router.post("/members/me/attendance", response_model=AttendanceCheckInResponse)
async def attendance_check_in(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """오늘 출석하고 그날 칸의 무상 크레딧(만료 없음)을 받는다. 같은 날 두 번째는 200·already=true.
    꺼져 있으면 403 `ATTENDANCE_DISABLED`, 게스트는 403 `GUEST_NOT_ALLOWED`."""
    await _require_member(db, member_id)
    try:
        result = await attendance.check_in(db, member_id=member_id)
    except attendance.AttendanceDisabled:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail={"code": "ATTENDANCE_DISABLED"}
        ) from None
    balance, _paid, _free = await get_balance(db, member_id)
    await db.commit()
    return AttendanceCheckInResponse(
        granted=result.granted,
        day=result.day,
        streak=result.streak,
        checked_today=True,
        already=result.already,
        credit_balance=balance,
    )


def _package_list(
    rows, pricing: RegionalPricing, settings: Settings, *, free_access: bool = False
) -> PackageListResponse:
    """지역 가격으로 목록을 만든다. 이 지역 가격이 없는 상품은 빼고 낸다(살 수 없다)."""
    region = pricing.region
    items: list[PackageItem] = []
    for p in rows:
        minor = pricing.minor_price(p)
        if minor is None and region.is_overseas:
            continue
        items.append(
            PackageItem(
                id=p.id,
                credits=(p.paid_credit or 0) + (p.bonus_credit or 0),
                price=p.price if not region.is_overseas else to_display(minor, region.currency),
                currency=region.currency,
            )
        )
    return PackageListResponse(
        packages=items,
        country=region.country,
        payment_method=region.method,
        payment_available=False if free_access else payment_available(region, settings),
        free_access=free_access,
    )


@router.get(
    "/credits/packages",
    response_model=PackageListResponse,
    response_model_exclude_unset=True,
)
async def packages(
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """상시 상품 가격표.

    웹은 접속 국가(`CloudFront-Viewer-Country`)에 맞는 통화로 낸다(해외는 PayPal).
    앱(iOS·안드로이드)은 스토어가 현지 가격을 정하므로 지역 가격표를 거치지 않고 원래
    상품(KRW)에 항목마다 `store_product_id`(매핑이 없으면 null)를 더한다. 앱은 null 인
    항목을 감춘다 — 판매 중(가격 > 0)이면서 매핑이 있는 상품만 앱에 보인다.
    """
    rows = await list_packages(db)
    # 해외 접속자 무료면 살 이유가 없다 — 화면이 충전 진입점을 숨기라고 알린다.
    # 백엔드 결제 경로(PayPal·인앱결제)는 그대로 둔다(스위치를 끄면 다시 쓴다).
    free_access = await viewer_pays_nothing(db)
    platform = store_platform(request.headers)
    if platform:
        store_ids = await product_ids_for(db, platform)
        items = []
        for p in rows:
            item = PackageItem(
                id=p.id,
                credits=(p.paid_credit or 0) + (p.bonus_credit or 0),
                price=p.price,
                currency=CURRENCY_KRW,
            )
            item.store_product_id = store_ids.get(p.id)
            items.append(item)
        if free_access:
            return PackageListResponse(
                packages=items, payment_available=False, free_access=True
            )
        return PackageListResponse(packages=items, free_access=False)
    country = viewer_country(request, settings)
    pricing = await regional_pricing(db, country)
    return _package_list(rows, pricing, settings, free_access=free_access)


@router.get(
    "/credits/offers/{offer_code}",
    response_model=PackageListResponse,
    # 특가 상품은 스토어 상품이 아니다 — `store_product_id` 를 싣지 않는다.
    response_model_exclude_unset=True,
)
async def offer_packages(
    offer_code: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """특가 창 하나에 걸린 상품. 창이 닫혀 있으면 빈 목록이다.

    닫힌 창을 404 로 하지 않는 이유: 화면은 "지금 보여 줄 게 없다"만 알면 되고, 운영자가
    스위치를 끈 것과 상품을 다 내린 것을 구분할 필요가 없다.
    """
    if not is_known_offer(offer_code):
        raise HTTPException(status_code=404, detail="특가를 찾을 수 없습니다.")
    pricing = await regional_pricing(db, viewer_country(request, settings))
    free_access = await viewer_pays_nothing(db)
    if not await is_offer_open(db, offer_code):
        return _package_list([], pricing, settings, free_access=free_access)
    rows = await list_offer_packages(db, offer_code)
    return _package_list(rows, pricing, settings, free_access=free_access)


def _balance_after(row) -> int | None:
    """거래 직후 잔액. 두 칸 다 비었으면(잔액 기록 이전의 옛 내역) 모른다."""
    if row.paid_balance_after is None and row.free_balance_after is None:
        return None
    return (row.paid_balance_after or 0) + (row.free_balance_after or 0)


@router.get("/members/me/payments", response_model=PaymentListResponse)
async def payments(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await list_payments(db, member_id)
    expiries = await granted_lot_expiries(db, [r.id for r in rows])
    return PaymentListResponse(
        items=[
            PaymentRow(
                id=r.id,
                transaction_type=r.transaction_type,
                change_amount=r.change_amount,
                paid_amount=r.paid_amount,
                free_amount=r.free_amount,
                created_at=r.created_at,
                expires_at=expiries.get(r.id),
                description=r.reason,
                balance_after=_balance_after(r),
            )
            for r in rows
        ]
    )


@router.get("/members/me/feedback", response_model=FeedbackStatusResponse)
async def feedback_status(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """스테이지 클리어 뒤 앱 안 피드백을 물을지. ask 가 true 일 때만 묻는다."""
    await _require_member(db, member_id)
    return _feedback_view(await feedback.read_status(db, member_id=member_id))


def _feedback_view(view: feedback.FeedbackStatus) -> FeedbackStatusResponse:
    return FeedbackStatusResponse(
        enabled=view.enabled, reward=view.reward, submitted=view.submitted, ask=view.ask
    )


@router.post("/members/me/feedback/dismiss", response_model=FeedbackStatusResponse)
async def feedback_dismiss(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """피드백 창을 그냥 닫았다. 며칠(`promo.feedback.retry_days`) 뒤에 다시 묻고,
    `promo.feedback.max_asks` 번 닫으면 더 묻지 않는다. 바뀐 상태를 돌려준다."""
    await _require_member(db, member_id)
    await feedback.dismiss(db, member_id=member_id)
    view = await feedback.read_status(db, member_id=member_id)
    await db.commit()
    return _feedback_view(view)


@router.post("/members/me/feedback", response_model=FeedbackSubmitResponse)
async def feedback_submit(
    body: FeedbackSubmitRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """앱 안 피드백을 남기고 처음 한 번 무상 크레딧(만료 없음)을 받는다. 두 번째는 200·already=true.
    꺼져 있으면 403 `FEEDBACK_DISABLED`, 정산된 통화가 두 번 미만이면 403 `FEEDBACK_NOT_ELIGIBLE`,
    게스트는 403 `GUEST_NOT_ALLOWED`.
    스토어 리뷰와 무관하다 — 스토어 리뷰 보상은 정책 위반(`services.credit.feedback`)."""
    await _require_member(db, member_id)
    try:
        result = await feedback.submit(
            db,
            member_id=member_id,
            rating=body.rating,
            comment=body.comment,
            platform=body.platform,
            locale=body.locale,
        )
    except feedback.FeedbackDisabled:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail={"code": "FEEDBACK_DISABLED"}
        ) from None
    except feedback.FeedbackNotEligible:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail={"code": "FEEDBACK_NOT_ELIGIBLE"}
        ) from None
    balance, _paid, _free = await get_balance(db, member_id)
    await db.commit()
    return FeedbackSubmitResponse(
        granted=result.granted, already=result.already, credit_balance=balance
    )


@router.get("/members/me/call-allowance")
async def call_allowance_status(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """크레딧 잔액과 별도인 오늘의 미예약 통화 시간(초). KST 자정에 초기화한다."""
    from datetime import datetime, timezone
    from app.services.credit import call_allowance

    if not get_settings().subscription_allowance_enabled:
        raise HTTPException(404, detail={"code": "SUBSCRIPTIONS_UNAVAILABLE"})
    row = await call_allowance.entitlement(db, member_id)
    return await call_allowance.view(db, member_id, datetime.now(timezone.utc), row)
