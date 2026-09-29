from fastapi import APIRouter, Depends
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
from app.services.credit import list_packages, list_payments, settle_expired_credits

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
