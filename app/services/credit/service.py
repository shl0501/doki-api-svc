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
    return list(await db.scalars(select(CreditPackage).order_by(CreditPackage.id)))


async def list_payments(db: AsyncSession, member_id: int, limit: int = 50) -> list[CreditHistory]:
    return list(
        await db.scalars(
            select(CreditHistory)
            .where(CreditHistory.member_id == member_id)
            .order_by(CreditHistory.id.desc())
            .limit(limit)
        )
    )
