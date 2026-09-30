from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_package import CreditPackage
from app.models.credit.user_credit import UserCredit


async def get_balance(db: AsyncSession, member_id: int) -> tuple[int, int, int]:
    row = await db.scalar(
        select(UserCredit).where(UserCredit.user_id == member_id).order_by(UserCredit.id)
    )
    if row is None:
        return 0, 0, 0
    return int(row.total_credit or 0), int(row.paid_credit or 0), int(row.free_credit or 0)


async def list_packages(db: AsyncSession) -> list[CreditPackage]:
    # 과거 콘텐츠 시드에는 가격을 정하기 전 만들어 둔 0원 placeholder가 있다.
    # 결제 준비는 0원 패키지를 거절하므로 목록에서도 처음부터 노출하지 않는다.
    return list(
        await db.scalars(
            select(CreditPackage)
            .where(
                CreditPackage.price > 0,
                CreditPackage.paid_credit.is_not(None),
                CreditPackage.paid_credit > 0,
                # 특가 창 전용 상품은 상시 가격표에 섞지 않는다.
                CreditPackage.offer_code.is_(None),
            )
            .order_by(CreditPackage.id)
        )
    )


async def list_offer_packages(db: AsyncSession, offer_code: str) -> list[CreditPackage]:
    """특가 창 하나에 걸린 상품. 싼 것부터 낸다."""
    return list(
        await db.scalars(
            select(CreditPackage)
            .where(
                CreditPackage.offer_code == offer_code,
                CreditPackage.price > 0,
                CreditPackage.paid_credit.is_not(None),
                CreditPackage.paid_credit > 0,
            )
            .order_by(CreditPackage.price, CreditPackage.id)
        )
    )


async def list_payments(db: AsyncSession, member_id: int, limit: int = 50) -> list[CreditHistory]:
    return list(
        await db.scalars(
            select(CreditHistory)
            .where(CreditHistory.member_id == member_id)
            .order_by(CreditHistory.id.desc())
            .limit(limit)
        )
    )
