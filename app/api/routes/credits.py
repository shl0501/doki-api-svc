from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.payment.orders import CURRENCY_KRW
from app.api.deps import get_required_member_id
from app.api.schemas.credit import (
    BalanceResponse,
    PackageItem,
    PackageListResponse,
    PaymentListResponse,
    PaymentRow,
)
from app.db.session import get_db
from app.services.credit import (
    granted_lot_expiries,
    list_offer_packages,
    list_packages,
    list_payments,
    settle_expired_credits,
)
from app.services.credit.offers import is_known_offer, is_offer_open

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


@router.get("/credits/packages", response_model=PackageListResponse)
async def packages(db: AsyncSession = Depends(get_db)):
    rows = await list_packages(db)
    return PackageListResponse(
        packages=[
            PackageItem(
                id=p.id,
                credits=(p.paid_credit or 0) + (p.bonus_credit or 0),
                price=p.price,
                currency=CURRENCY_KRW,
            )
            for p in rows
        ]
    )


@router.get("/credits/offers/{offer_code}", response_model=PackageListResponse)
async def offer_packages(offer_code: str, db: AsyncSession = Depends(get_db)):
    """특가 창 하나에 걸린 상품. 창이 닫혀 있으면 빈 목록이다.

    닫힌 창을 404 로 하지 않는 이유: 화면은 "지금 보여 줄 게 없다"만 알면 되고, 운영자가
    스위치를 끈 것과 상품을 다 내린 것을 구분할 필요가 없다.
    """
    if not is_known_offer(offer_code):
        raise HTTPException(status_code=404, detail="특가를 찾을 수 없습니다.")
    if not await is_offer_open(db, offer_code):
        return PackageListResponse(packages=[])
    rows = await list_offer_packages(db, offer_code)
    return PackageListResponse(
        packages=[
            PackageItem(
                id=p.id,
                credits=(p.paid_credit or 0) + (p.bonus_credit or 0),
                price=p.price,
                currency=CURRENCY_KRW,
            )
            for p in rows
        ]
    )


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
