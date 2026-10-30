from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from datetime import datetime

from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_lot import CreditLot
from app.models.credit.credit_lot_movement import CreditLotMovement
from app.models.credit.credit_package import CreditPackage
from app.models.credit.user_credit import UserCredit


async def get_balance(db: AsyncSession, member_id: int) -> tuple[int, int, int]:
    row = await db.scalar(
        select(UserCredit).where(UserCredit.party_id == member_id).order_by(UserCredit.id)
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
            .where(CreditHistory.party_id == member_id)
            .order_by(CreditHistory.id.desc())
            .limit(limit)
        )
    )


async def granted_lot_expiries(
    db: AsyncSession, history_ids: list[int]
) -> dict[int, datetime | None]:
    """내역마다, 그 내역으로 들어온 크레딧의 유효기간.

    한 번의 충전은 유상 lot 과 무상 lot 을 따로 만든다. 둘의 기한이 다르면 **유상 것**을
    낸다. 유상이 없으면(이벤트 지급) 무상 것 중 가장 이른 날이다. 크레딧이 들어온 적이
    없는 내역은 결과에 없다.
    """
    if not history_ids:
        return {}
    rows = (
        await db.execute(
            select(
                CreditLotMovement.credit_history_id,
                CreditLot.credit_type,
                CreditLot.expires_at,
            )
            .join(CreditLot, CreditLot.id == CreditLotMovement.credit_lot_id)
            .where(
                CreditLotMovement.credit_history_id.in_(history_ids),
                CreditLotMovement.amount_delta > 0,
            )
            .order_by(CreditLotMovement.id)
        )
    ).all()
    paid: dict[int, datetime | None] = {}
    free: dict[int, datetime | None] = {}
    for history_id, credit_type, expires_at in rows:
        bucket = paid if credit_type == "paid" else free
        current = bucket.get(history_id)
        if history_id not in bucket or (
            expires_at is not None and (current is None or expires_at < current)
        ):
            bucket[history_id] = expires_at
    return {**free, **paid}
