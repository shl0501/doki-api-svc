"""크레딧 원장 쓰기 — 적립과 회수.

`service.py` 가 읽기라면 이쪽은 쓰기다. 돈이 크레딧으로 바뀌는 유일한 지점이라
세 표가 **한 트랜잭션 안에서 함께** 움직여야 한다.

    user_credit    지금 잔액 (빠른 조회용 합계)
    credit_lot     언제 받은 몇 개가 몇 개 남았나 (만료·선입선출의 근거)
    credit_history 무슨 일이 있었나 (사용자에게 보여줄 내역)

셋 중 하나만 어긋나면 잔액과 내역이 안 맞는다. 그래서 여기서는 `commit` 하지
않는다 — 호출자(결제 승인)가 payment 행까지 묶어 한 번에 커밋한다.

## 동시성

같은 회원이 두 결제를 동시에 끝내면 `user_credit` 한 행을 둘이 읽고 각자 더해
쓰는 lost update 가 난다. `with_for_update()` 로 행을 잠근 뒤 읽는다.
SQLite(테스트)는 이 절을 무시하지만 어차피 직렬 실행이라 문제가 없다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_lot import CreditLot
from app.models.credit.user_credit import UserCredit

logger = logging.getLogger(__name__)

#: credit_lot.credit_type. user_credit 의 컬럼 이름(paid_credit·free_credit)과
#: 짝을 맞춘다 — 한쪽만 "bonus" 라고 부르면 합계를 맞출 때마다 번역해야 한다.
LOT_PAID = "paid"
LOT_FREE = "free"

TX_CHARGE = "충전"
TX_REFUND = "환불"


async def _locked_user_credit(db: AsyncSession, member_id: int) -> UserCredit:
    """회원의 잔액 행을 잠그고 가져온다. 없으면 만든다.

    처음 충전하는 회원은 행이 없다. 두 요청이 동시에 그 상태를 보면 둘 다 만들려
    들지만 `uq_user_credit_user` 가 한쪽을 떨군다 — 떨어진 쪽은 상대가 만든 행을
    다시 읽는다.
    """
    stmt = select(UserCredit).where(UserCredit.user_id == member_id).order_by(UserCredit.id)
    row = await db.scalar(stmt.with_for_update())
    if row is not None:
        return row

    row = UserCredit(user_id=member_id, paid_credit=0, free_credit=0, total_credit=0)
    try:
        # 중첩 트랜잭션(SAVEPOINT)으로 감싼다. 그냥 flush 하다 IntegrityError 가
        # 나면 세션 전체가 롤백 대기 상태가 돼서, 뒤이어 다시 읽을 수가 없다.
        #
        # `db.add` 는 반드시 이 블록 **안에서** 한다. 밖에서 add 하면 `begin_nested()`
        # 가 진입하며 autoflush 를 돌려, INSERT 가 SAVEPOINT 밖에서 터진다.
        async with db.begin_nested():
            db.add(row)
            await db.flush()
    except IntegrityError:
        row = await db.scalar(stmt.with_for_update())
        if row is None:  # pragma: no cover — 유일 제약이 있는 한 도달하지 않는다
            raise
    return row


def _sync_total(user_credit: UserCredit) -> None:
    user_credit.total_credit = int(user_credit.paid_credit or 0) + int(
        user_credit.free_credit or 0
    )


async def grant_credits(
    db: AsyncSession,
    *,
    member_id: int,
    paid: int,
    bonus: int,
    transaction_type: str = TX_CHARGE,
    bonus_expire_days: int = 0,
    now: datetime | None = None,
) -> CreditHistory:
    """유상 `paid` 개와 무상 `bonus` 개를 적립한다.

    유·무상을 **다른 lot 으로 나눈다**. 환불할 때 유상만 돌려주고, 소멸시효도
    무상에만 걸리기 때문이다. 하나로 합치면 나중에 갈라낼 수가 없다.

    `bonus_expire_days` 가 0 이면 만료 없음(`expires_at=None`)이다. 정책이 정해지기
    전까지 만료일을 지어내지 않는다.
    """
    if paid < 0 or bonus < 0:
        raise ValueError("credit amounts must not be negative")
    if paid == 0 and bonus == 0:
        raise ValueError("nothing to grant")

    moment = now or datetime.now(timezone.utc)
    user_credit = await _locked_user_credit(db, member_id)

    if paid:
        db.add(
            CreditLot(
                user_credit_id=user_credit.id,
                credit_type=LOT_PAID,
                initial_amount=paid,
                remaining_amount=paid,
                expires_at=None,
            )
        )
    if bonus:
        db.add(
            CreditLot(
                user_credit_id=user_credit.id,
                credit_type=LOT_FREE,
                initial_amount=bonus,
                remaining_amount=bonus,
                expires_at=(
                    moment + timedelta(days=bonus_expire_days) if bonus_expire_days else None
                ),
            )
        )

    user_credit.paid_credit = int(user_credit.paid_credit or 0) + paid
    user_credit.free_credit = int(user_credit.free_credit or 0) + bonus
    _sync_total(user_credit)

    history = CreditHistory(
        member_id=member_id,
        user_credit_id=user_credit.id,
        transaction_type=transaction_type,
        change_amount=paid + bonus,
        paid_amount=paid,
        free_amount=bonus,
        paid_balance_after=user_credit.paid_credit,
        free_balance_after=user_credit.free_credit,
    )
    db.add(history)
    await db.flush()
    return history


async def _drain_lots(
    db: AsyncSession, user_credit_id: int, credit_type: str, amount: int
) -> int:
    """`credit_type` lot 에서 최대 `amount` 개를 덜어내고 실제로 덜어낸 수를 낸다.

    **늦게 받은 것부터** 깎는다(후입선출). 환불은 방금 산 것을 무르는 일이므로
    방금 들어온 lot 을 되돌리는 게 맞다. 소비는 반대로 먼저 받은 것·먼저 만료되는
    것부터 쓰는 게 맞지만, 소비는 아직 이 코드베이스에 없다.
    """
    if amount <= 0:
        return 0
    lots = list(
        await db.scalars(
            select(CreditLot)
            .where(
                CreditLot.user_credit_id == user_credit_id,
                CreditLot.credit_type == credit_type,
                CreditLot.remaining_amount > 0,
            )
            .order_by(CreditLot.id.desc())
            .with_for_update()
        )
    )
    drained = 0
    for lot in lots:
        if drained >= amount:
            break
        take = min(int(lot.remaining_amount or 0), amount - drained)
        lot.remaining_amount = int(lot.remaining_amount or 0) - take
        drained += take
    return drained


async def revoke_credits(
    db: AsyncSession,
    *,
    member_id: int,
    paid: int,
    bonus: int,
    transaction_type: str = TX_REFUND,
) -> tuple[CreditHistory | None, int, int]:
    """적립했던 크레딧을 되돌린다. `(내역, 회수한 유상, 회수한 무상)` 을 낸다.

    **이미 써 버린 크레딧은 되돌릴 수 없다.** 300개를 사서 250개를 쓴 사람을
    환불하면 50개만 회수되고 잔액은 0 에서 멈춘다 — 음수로 만들지 않는다. 음수
    잔액은 다음 결제 때 "충전했는데 잔액이 그대로"로 나타나 더 나쁜 문제가 된다.

    회수하지 못한 몫은 로그로 남긴다. 결제 금액은 전액 환불되는데 크레딧은 덜
    회수됐다면 그만큼이 손실이고, 운영이 알아야 하는 숫자다.
    """
    user_credit = await _locked_user_credit(db, member_id)

    took_paid = await _drain_lots(db, user_credit.id, LOT_PAID, paid)
    took_bonus = await _drain_lots(db, user_credit.id, LOT_FREE, bonus)

    # lot 합계보다 user_credit 이 적을 수도 있다(과거 데이터·수기 조정). 잔액 쪽도
    # 각자 0 에서 멈춘다.
    took_paid = min(took_paid, int(user_credit.paid_credit or 0))
    took_bonus = min(took_bonus, int(user_credit.free_credit or 0))

    if took_paid < paid or took_bonus < bonus:
        logger.warning(
            "credit revoke short: member=%s requested paid=%s bonus=%s "
            "revoked paid=%s bonus=%s (이미 사용된 분은 회수되지 않는다)",
            member_id,
            paid,
            bonus,
            took_paid,
            took_bonus,
        )

    if not took_paid and not took_bonus:
        await db.flush()
        return None, 0, 0

    user_credit.paid_credit = int(user_credit.paid_credit or 0) - took_paid
    user_credit.free_credit = int(user_credit.free_credit or 0) - took_bonus
    _sync_total(user_credit)

    history = CreditHistory(
        member_id=member_id,
        user_credit_id=user_credit.id,
        transaction_type=transaction_type,
        change_amount=-(took_paid + took_bonus),
        paid_amount=-took_paid,
        free_amount=-took_bonus,
        paid_balance_after=user_credit.paid_credit,
        free_balance_after=user_credit.free_credit,
    )
    db.add(history)
    await db.flush()
    return history, took_paid, took_bonus
