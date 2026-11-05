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

import calendar
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import DomainError
from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_lot import CreditLot
from app.models.credit.credit_lot_movement import CreditLotMovement
from app.models.credit.user_credit import UserCredit

logger = logging.getLogger(__name__)

#: credit_lot.credit_type. user_credit 의 컬럼 이름(paid_credit·free_credit)과
#: 짝을 맞춘다 — 한쪽만 "bonus" 라고 부르면 합계를 맞출 때마다 번역해야 한다.
LOT_PAID = "paid"
LOT_FREE = "free"

TX_CHARGE = "충전"
TX_REFUND = "환불"
TX_SPEND = "사용"
TX_EXPIRE = "만료"
TX_FORFEIT = "소멸"


class InsufficientCredit(DomainError, ValueError):
    """잔액이 모자란다. 402 `{code, message, required, available}`."""

    status_code = 402
    code = "INSUFFICIENT_CREDIT"

    def __init__(self, *, required: int, available: int):
        self.required = required
        self.available = available
        super().__init__(
            "크레딧이 부족합니다.", extra={"required": required, "available": available}
        )


async def _locked_user_credit(db: AsyncSession, member_id: int) -> UserCredit:
    """회원의 잔액 행을 잠그고 가져온다. 없으면 만든다.

    처음 충전하는 회원은 행이 없다. 두 요청이 동시에 그 상태를 보면 둘 다 만들려
    들지만 `uq_user_credit_user` 가 한쪽을 떨군다 — 떨어진 쪽은 상대가 만든 행을
    다시 읽는다.
    """
    stmt = select(UserCredit).where(UserCredit.party_id == member_id).order_by(UserCredit.id)
    row = await db.scalar(stmt.with_for_update())
    if row is not None:
        return row

    row = UserCredit(party_id=member_id, paid_credit=0, free_credit=0, total_credit=0)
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


def _months_after(moment: datetime, months: int) -> datetime:
    """달력으로 `months` 개월 뒤의 같은 시각.

    일수(365일)로 세지 않는다. "결제한 시점부터 1년"이라고 고지했는데 윤년이 낀
    해에 365일을 더하면 하루 먼저 끝난다. 그 달에 같은 날이 없으면(1월 31일의
    한 달 뒤) 그 달 말일로 당긴다.
    """
    index = moment.month - 1 + months
    year = moment.year + index // 12
    month = index % 12 + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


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
    paid_expire_months: int = 0,
    now: datetime | None = None,
    reason: str | None = None,
    reference_type: str | None = None,
    reference_id: int | None = None,
    idempotency_key: str | None = None,
) -> CreditHistory:
    """유상 `paid` 개와 무상 `bonus` 개를 적립한다.

    유·무상을 **다른 lot 으로 나눈다**. 환불할 때 유상만 돌려주고, 유효기간도
    둘이 따로 돌기 때문이다. 하나로 합치면 나중에 갈라낼 수가 없다.

    `bonus_expire_days`·`paid_expire_months` 가 0 이면 만료 없음(`expires_at=None`)
    이다. 호출자가 정책 값을 넘기지 않으면 만료일을 지어내지 않는다.

    유상 만료일은 **적립하는 순간에** lot 에 박는다. 나중에 정책을 바꿔도 이미 산
    크레딧의 기한은 구매 화면에 고지한 그대로 남는다.
    """
    if paid < 0 or bonus < 0:
        raise ValueError("credit amounts must not be negative")
    if bonus_expire_days < 0 or paid_expire_months < 0:
        raise ValueError("expiry must not be negative")
    if paid == 0 and bonus == 0:
        raise ValueError("nothing to grant")

    if idempotency_key is not None:
        # 같은 키의 적립이 이미 있으면 **그 내역을 낸다**. 멱등 연산의 두 번째 호출은
        # 실패가 아니라 "이미 됐다"다. 유니크 제약(`uq_credit_history_member_idempotency`)
        # 은 여기를 뚫고 들어온 동시 호출을 막는 마지막 방벽으로만 남는다.
        existing = await db.scalar(
            select(CreditHistory).where(
                CreditHistory.party_id == member_id,
                CreditHistory.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            return existing

    moment = now or datetime.now(timezone.utc)
    user_credit = await _locked_user_credit(db, member_id)

    lots: list[tuple[CreditLot, int]] = []
    if paid:
        paid_lot = CreditLot(
            user_credit_id=user_credit.id,
            credit_type=LOT_PAID,
            initial_amount=paid,
            remaining_amount=paid,
            expires_at=(
                _months_after(moment, paid_expire_months) if paid_expire_months else None
            ),
        )
        db.add(paid_lot)
        lots.append((paid_lot, paid))
    if bonus:
        free_lot = CreditLot(
            user_credit_id=user_credit.id,
            credit_type=LOT_FREE,
            initial_amount=bonus,
            remaining_amount=bonus,
            expires_at=(
                moment + timedelta(days=bonus_expire_days) if bonus_expire_days else None
            ),
        )
        db.add(free_lot)
        lots.append((free_lot, bonus))

    user_credit.paid_credit = int(user_credit.paid_credit or 0) + paid
    user_credit.free_credit = int(user_credit.free_credit or 0) + bonus
    _sync_total(user_credit)

    history = CreditHistory(
        party_id=member_id,
        user_credit_id=user_credit.id,
        transaction_type=transaction_type,
        change_amount=paid + bonus,
        paid_amount=paid,
        free_amount=bonus,
        paid_balance_after=user_credit.paid_credit,
        free_balance_after=user_credit.free_credit,
        reason=reason,
        reference_type=reference_type,
        reference_id=reference_id,
        idempotency_key=idempotency_key,
    )
    db.add(history)
    await db.flush()
    for lot, amount in lots:
        db.add(
            CreditLotMovement(
                credit_history_id=history.id,
                credit_lot_id=lot.id,
                amount_delta=amount,
            )
        )
    await db.flush()
    return history


async def _record_expired_lots(
    db: AsyncSession,
    *,
    user_credit: UserCredit,
    member_id: int,
    now: datetime,
) -> CreditHistory | None:
    """이미 만료된 lot 을 잔액과 원장에서 함께 제거한다. 유상·무상을 가리지 않는다.

    잔액 조회 worker가 늦어도 구매 시점에는 반드시 실행된다. 그래서 만료된
    크레딧으로 결제하는 틈이 생기지 않는다.

    `expires_at` 이 없는 lot 은 건드리지 않는다 — 유효기간을 고지하기 전에 산 유상
    크레딧에 사후에 기한을 씌우지 않는다.
    """
    lots = list(
        await db.scalars(
            select(CreditLot)
            .where(
                CreditLot.user_credit_id == user_credit.id,
                CreditLot.remaining_amount > 0,
                CreditLot.expires_at.is_not(None),
                CreditLot.expires_at <= now,
            )
            .order_by(CreditLot.expires_at, CreditLot.id)
            .with_for_update()
        )
    )
    # 무상만 만료된 내역은 예전 문구 그대로 둔다 — 이미 쌓인 내역과 같은 글이어야 한다.
    return await _empty_lots(
        db,
        user_credit=user_credit,
        member_id=member_id,
        lots=lots,
        transaction_type=TX_EXPIRE,
        reason=lambda paid: "크레딧 유효기간 만료" if paid else "무료 크레딧 유효기간 만료",
        reference_type="credit_expiry",
    )


async def forfeit_credits(db: AsyncSession, *, member_id: int) -> CreditHistory | None:
    """탈퇴로 남은 크레딧을 모두 소멸시킨다. 지갑이 없거나 남은 게 없으면 원장에 적지 않는다.

    약관 제11조대로 남은 크레딧 처리 내용은 탈퇴 확정 전에 앱이 보여 준다. 여기서는 그 결과를
    원장에 한 줄로 남겨 지갑·lot·원장 합계가 탈퇴 뒤에도 맞게 한다.
    """
    user_credit = await db.scalar(
        select(UserCredit).where(UserCredit.party_id == member_id).with_for_update()
    )
    if user_credit is None:
        return None
    lots = list(
        await db.scalars(
            select(CreditLot)
            .where(CreditLot.user_credit_id == user_credit.id, CreditLot.remaining_amount > 0)
            .order_by(CreditLot.id)
            .with_for_update()
        )
    )
    return await _empty_lots(
        db,
        user_credit=user_credit,
        member_id=member_id,
        lots=lots,
        transaction_type=TX_FORFEIT,
        reason=lambda _paid: "회원 탈퇴로 소멸",
        reference_type="member_withdrawal",
    )


async def _empty_lots(
    db: AsyncSession,
    *,
    user_credit: UserCredit,
    member_id: int,
    lots: list[CreditLot],
    transaction_type: str,
    reason,
    reference_type: str,
) -> CreditHistory | None:
    """주어진 lot 의 남은 양을 잔액과 함께 0 으로 만들고 원장 한 줄과 lot 이동으로 남긴다."""
    amounts = [(lot, int(lot.remaining_amount)) for lot in lots]
    paid = sum(amount for lot, amount in amounts if lot.credit_type == LOT_PAID)
    free = sum(amount for lot, amount in amounts if lot.credit_type == LOT_FREE)
    if not paid and not free:
        return None
    if int(user_credit.free_credit) < free:
        raise RuntimeError("credit lot total exceeds cached free balance")
    if int(user_credit.paid_credit) < paid:
        raise RuntimeError("credit lot total exceeds cached paid balance")

    for lot, _ in amounts:
        lot.remaining_amount = 0
    user_credit.paid_credit -= paid
    user_credit.free_credit -= free
    _sync_total(user_credit)
    history = CreditHistory(
        party_id=member_id,
        user_credit_id=user_credit.id,
        transaction_type=transaction_type,
        change_amount=-(paid + free),
        paid_amount=-paid,
        free_amount=-free,
        paid_balance_after=user_credit.paid_credit,
        free_balance_after=user_credit.free_credit,
        reason=reason(paid),
        reference_type=reference_type,
    )
    db.add(history)
    await db.flush()
    for lot, amount in amounts:
        db.add(
            CreditLotMovement(
                credit_history_id=history.id,
                credit_lot_id=lot.id,
                amount_delta=-amount,
            )
        )
    await db.flush()
    return history


async def settle_expired_credits(
    db: AsyncSession,
    *,
    member_id: int,
    now: datetime | None = None,
    create_wallet: bool = True,
) -> tuple[UserCredit | None, CreditHistory | None]:
    wallet = (
        await _locked_user_credit(db, member_id)
        if create_wallet
        else await db.scalar(
            select(UserCredit)
            .where(UserCredit.party_id == member_id)
            .with_for_update()
        )
    )
    if wallet is None:
        return None, None
    history = await _record_expired_lots(
        db, user_credit=wallet, member_id=member_id, now=now or datetime.now(timezone.utc)
    )
    return wallet, history


async def spend_credits(
    db: AsyncSession,
    *,
    member_id: int,
    amount: int,
    transaction_type: str = TX_SPEND,
    reason: str | None = None,
    reference_type: str | None = None,
    reference_id: int | None = None,
    idempotency_key: str | None = None,
    now: datetime | None = None,
) -> tuple[CreditHistory, int, int]:
    """무료(만료 임박순) 다음 유료(만료 임박순, 기한 없는 것은 맨 뒤) 순으로 소비한다."""
    if amount <= 0:
        raise ValueError("spend amount must be positive")
    moment = now or datetime.now(timezone.utc)
    wallet = await _locked_user_credit(db, member_id)
    await _record_expired_lots(
        db, user_credit=wallet, member_id=member_id, now=moment
    )
    available = int(wallet.total_credit)
    if available < amount:
        raise InsufficientCredit(required=amount, available=available)

    lots = list(
        await db.scalars(
            select(CreditLot)
            .where(
                CreditLot.user_credit_id == wallet.id,
                CreditLot.remaining_amount > 0,
                (CreditLot.expires_at.is_(None)) | (CreditLot.expires_at > moment),
            )
            .order_by(
                case((CreditLot.credit_type == LOT_FREE, 0), else_=1),
                case((CreditLot.expires_at.is_(None), 1), else_=0),
                CreditLot.expires_at,
                CreditLot.id,
            )
            .with_for_update()
        )
    )
    remaining = amount
    used: list[tuple[CreditLot, int]] = []
    spent_free = 0
    spent_paid = 0
    for lot in lots:
        if remaining == 0:
            break
        take = min(int(lot.remaining_amount), remaining)
        lot.remaining_amount -= take
        remaining -= take
        used.append((lot, take))
        if lot.credit_type == LOT_FREE:
            spent_free += take
        else:
            spent_paid += take
    if remaining:
        # 캐시 잔액과 lot 합계가 다르면 임의로 음수를 만들지 않고 거래를 멈춘다.
        raise RuntimeError("credit lot total is lower than cached balance")

    wallet.free_credit -= spent_free
    wallet.paid_credit -= spent_paid
    _sync_total(wallet)
    history = CreditHistory(
        party_id=member_id,
        user_credit_id=wallet.id,
        transaction_type=transaction_type,
        change_amount=-amount,
        paid_amount=-spent_paid,
        free_amount=-spent_free,
        paid_balance_after=wallet.paid_credit,
        free_balance_after=wallet.free_credit,
        reason=reason,
        reference_type=reference_type,
        reference_id=reference_id,
        idempotency_key=idempotency_key,
    )
    db.add(history)
    await db.flush()
    for lot, take in used:
        db.add(
            CreditLotMovement(
                credit_history_id=history.id,
                credit_lot_id=lot.id,
                amount_delta=-take,
            )
        )
    await db.flush()
    return history, spent_paid, spent_free


async def _drain_lots(
    db: AsyncSession, user_credit_id: int, credit_type: str, amount: int
) -> tuple[int, list[tuple[CreditLot, int]]]:
    """`credit_type` lot 에서 최대 `amount` 개를 덜어내고 실제로 덜어낸 수를 낸다.

    **늦게 받은 것부터** 깎는다(후입선출). 환불은 방금 산 것을 무르는 일이므로
    방금 들어온 lot 을 되돌리는 게 맞다. 소비는 반대로 먼저 받은 것·먼저 만료되는
    것부터 쓴다(`spend_credits`).
    """
    if amount <= 0:
        return 0, []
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
    changes: list[tuple[CreditLot, int]] = []
    for lot in lots:
        if drained >= amount:
            break
        take = min(int(lot.remaining_amount or 0), amount - drained)
        lot.remaining_amount = int(lot.remaining_amount or 0) - take
        drained += take
        changes.append((lot, take))
    return drained, changes


async def revoke_credits(
    db: AsyncSession,
    *,
    member_id: int,
    paid: int,
    bonus: int,
    transaction_type: str = TX_REFUND,
    reason: str | None = None,
    reference_type: str | None = None,
    reference_id: int | None = None,
) -> tuple[CreditHistory | None, int, int]:
    """적립했던 크레딧을 되돌린다. `(내역, 회수한 유상, 회수한 무상)` 을 낸다.

    **이미 써 버린 크레딧은 되돌릴 수 없다.** 300개를 사서 250개를 쓴 사람을
    환불하면 50개만 회수되고 잔액은 0 에서 멈춘다 — 음수로 만들지 않는다. 음수
    잔액은 다음 결제 때 "충전했는데 잔액이 그대로"로 나타나 더 나쁜 문제가 된다.

    회수하지 못한 몫은 로그로 남긴다. 결제 금액은 전액 환불되는데 크레딧은 덜
    회수됐다면 그만큼이 손실이고, 운영이 알아야 하는 숫자다.
    """
    user_credit = await _locked_user_credit(db, member_id)

    took_paid, paid_changes = await _drain_lots(db, user_credit.id, LOT_PAID, paid)
    took_bonus, bonus_changes = await _drain_lots(db, user_credit.id, LOT_FREE, bonus)

    # DB CHECK는 wallet 내부 합계만 보장하고 lot 합계까지는 보지 못한다. lot이 wallet보다
    # 많다면 일부만 조용히 고치지 않는다. 호출자 transaction을 실패시켜 운영 점검 대상으로
    # 남긴다.
    if took_paid > int(user_credit.paid_credit) or took_bonus > int(user_credit.free_credit):
        raise RuntimeError("credit lot total exceeds cached balance")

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
        party_id=member_id,
        user_credit_id=user_credit.id,
        transaction_type=transaction_type,
        change_amount=-(took_paid + took_bonus),
        paid_amount=-took_paid,
        free_amount=-took_bonus,
        paid_balance_after=user_credit.paid_credit,
        free_balance_after=user_credit.free_credit,
        reason=reason,
        reference_type=reference_type,
        reference_id=reference_id,
    )
    db.add(history)
    await db.flush()
    for lot, amount in paid_changes + bonus_changes:
        db.add(
            CreditLotMovement(
                credit_history_id=history.id,
                credit_lot_id=lot.id,
                amount_delta=-amount,
            )
        )
    await db.flush()
    return history, took_paid, took_bonus


async def revoke_payment_lots(db: AsyncSession, *, member_id: int, payment_id: int) -> int:
    """해당 결제로 생성한 lot만 회수한다. 다른 구매의 잔액을 대신 차감하지 않는다.

    회수된 lot은 즉시 만료시켜 뒤늦은 메시지 실패 환불로 부활하지 않도록 한다.
    호출자가 payment 상태 변경과 함께 커밋한다.
    """
    wallet = await _locked_user_credit(db, member_id)
    lots = (await db.scalars(select(CreditLot).where(
        CreditLot.user_credit_id == wallet.id,
        CreditLot.id.in_(select(CreditLotMovement.credit_lot_id).join(
            CreditHistory, CreditHistory.id == CreditLotMovement.credit_history_id
        ).where(CreditHistory.party_id == member_id,
                CreditHistory.idempotency_key == f"payment:{payment_id}:grant",
                CreditLotMovement.amount_delta > 0)),
    ).order_by(CreditLot.id).with_for_update())).all()
    now = datetime.now(timezone.utc)
    paid = sum(lot.remaining_amount for lot in lots if lot.credit_type == LOT_PAID)
    free = sum(lot.remaining_amount for lot in lots if lot.credit_type == LOT_FREE)
    if paid > wallet.paid_credit or free > wallet.free_credit:
        raise RuntimeError("credit lot total exceeds cached balance")
    changes = [(lot, lot.remaining_amount) for lot in lots]
    for lot in lots:
        lot.remaining_amount, lot.expires_at = 0, now
    wallet.paid_credit -= paid
    wallet.free_credit -= free
    _sync_total(wallet)
    history = CreditHistory(party_id=member_id, user_credit_id=wallet.id, transaction_type=TX_REFUND,
                            change_amount=-(paid + free), paid_amount=-paid, free_amount=-free,
                            paid_balance_after=wallet.paid_credit, free_balance_after=wallet.free_credit,
                            reason="구독 주문 환불에 따른 해당 크레딧 회수", reference_type="payment_cancel",
                            reference_id=payment_id, idempotency_key=f"subscription:{payment_id}:revoke")
    db.add(history)
    await db.flush()
    for lot, amount in changes:
        if amount:
            db.add(CreditLotMovement(credit_history_id=history.id, credit_lot_id=lot.id, amount_delta=-amount))
    await db.flush()
    return paid + free


async def restore_spend(
    db: AsyncSession,
    *,
    charge: CreditHistory,
    refund_key: str,
    reason: str,
    now: datetime | None = None,
) -> int:
    """사용 내역 `charge` 를 원래 lot 으로 돌려준다. 돌려준 크레딧 수를 낸다.

    이미 돌려줬으면(`refund_key`) 아무것도 하지 않는다. 그 사이 만료된 lot 의 몫은 되살리지
    않는다 — 환불로 만료를 넘기지 않는다(`commerce.refund_product_purchase` 와 같다).
    커밋은 부른 쪽이 한다.
    """
    member_id = charge.party_id
    refund_key = refund_key[:100]
    if await db.scalar(
        select(CreditHistory.id).where(
            CreditHistory.party_id == member_id,
            CreditHistory.idempotency_key == refund_key,
        )
    ) is not None:
        return 0

    moment = now or datetime.now(timezone.utc)
    wallet = await _locked_user_credit(db, member_id)
    rows = (
        await db.execute(
            select(CreditLotMovement, CreditLot)
            .join(CreditLot, CreditLot.id == CreditLotMovement.credit_lot_id)
            .where(
                CreditLotMovement.credit_history_id == charge.id,
                CreditLotMovement.amount_delta < 0,
            )
            .order_by(CreditLotMovement.id)
            .with_for_update()
        )
    ).all()
    restored: list[tuple[CreditLot, int]] = []
    restored_paid = 0
    restored_free = 0
    for movement, lot in rows:
        amount = -int(movement.amount_delta)
        expires_at = lot.expires_at
        if expires_at is not None and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at is not None and expires_at <= moment:
            continue
        amount = min(amount, int(lot.initial_amount) - int(lot.remaining_amount))
        if amount <= 0:
            continue
        lot.remaining_amount += amount
        restored.append((lot, amount))
        if lot.credit_type == LOT_FREE:
            restored_free += amount
        else:
            restored_paid += amount

    wallet.paid_credit += restored_paid
    wallet.free_credit += restored_free
    _sync_total(wallet)
    history = CreditHistory(
        party_id=member_id,
        user_credit_id=wallet.id,
        transaction_type=TX_REFUND,
        change_amount=restored_paid + restored_free,
        paid_amount=restored_paid,
        free_amount=restored_free,
        paid_balance_after=wallet.paid_credit,
        free_balance_after=wallet.free_credit,
        reason=reason,
        reference_type=charge.reference_type,
        reference_id=charge.reference_id,
        idempotency_key=refund_key,
    )
    db.add(history)
    await db.flush()
    for lot, amount in restored:
        db.add(
            CreditLotMovement(
                credit_history_id=history.id,
                credit_lot_id=lot.id,
                amount_delta=amount,
            )
        )
    await db.flush()
    return restored_paid + restored_free
