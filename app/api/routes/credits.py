from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.credit import (
    BalanceResponse,
    PackageItem,
    PackageListResponse,
    PaymentListResponse,
    PaymentRow,
)
from app.db.session import get_db
from app.services.credit import get_balance, list_packages, list_payments

router = APIRouter(prefix="/api/v1", tags=["credits"])


@router.get("/members/me/credits", response_model=BalanceResponse)
async def credits_balance(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    total, paid, free = await get_balance(db, member_id)
    return BalanceResponse(balance=total, paid_credit=paid, free_credit=free)


@router.get("/credits/packages", response_model=PackageListResponse)
async def packages(db: AsyncSession = Depends(get_db)):
    rows = await list_packages(db)
    return PackageListResponse(
        packages=[
            PackageItem(id=p.id, credits=(p.paid_credit or 0) + (p.bonus_credit or 0), price=p.price)
            for p in rows
        ]
    )


@router.get("/members/me/payments", response_model=PaymentListResponse)
async def payments(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await list_payments(db, member_id)
    return PaymentListResponse(
        items=[
            PaymentRow(id=r.id, transaction_type=r.transaction_type, change_amount=r.change_amount)
            for r in rows
        ]
    )
