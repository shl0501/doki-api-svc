"""크레딧 적립·회수. 잔액·lot·내역 셋이 항상 서로 맞아야 한다."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_lot import CreditLot
from app.models.credit.user_credit import UserCredit
from app.models.member.member import Member
from app.services.credit import (
    LOT_FREE,
    LOT_PAID,
    InsufficientCredit,
    get_balance,
    grant_credits,
    revoke_credits,
    settle_expired_credits,
    spend_credits,
)


async def _member(db, mid=1):
    db.add(Member(id=mid, status="active"))
    await db.flush()
    return mid


async def test_grant_creates_user_credit_row_on_first_charge(db):
    mid = await _member(db)
    await grant_credits(db, member_id=mid, paid=300, bonus=30)

    total, paid, free = await get_balance(db, mid)
    assert (total, paid, free) == (330, 300, 30)


async def test_grant_splits_paid_and_bonus_into_separate_lots(db):
    """유상·무상을 한 lot 으로 합치면 환불 때 갈라낼 수 없다."""
    mid = await _member(db)
    await grant_credits(db, member_id=mid, paid=300, bonus=30)

    lots = list(await db.scalars(select(CreditLot).order_by(CreditLot.id)))
    assert [(lot.credit_type, lot.initial_amount, lot.remaining_amount) for lot in lots] == [
        (LOT_PAID, 300, 300),
        (LOT_FREE, 30, 30),
    ]


async def test_grant_writes_history_with_balance_after(db):
    mid = await _member(db)
    await grant_credits(db, member_id=mid, paid=300, bonus=30)

    row = await db.scalar(select(CreditHistory))
    assert row.transaction_type == "충전"
    assert row.change_amount == 330
    assert (row.paid_amount, row.free_amount) == (300, 30)
    assert (row.paid_balance_after, row.free_balance_after) == (300, 30)


async def test_grant_accumulates_across_charges(db):
    mid = await _member(db)
    await grant_credits(db, member_id=mid, paid=300, bonus=30)
    await grant_credits(db, member_id=mid, paid=100, bonus=0)

    total, paid, free = await get_balance(db, mid)
    assert (total, paid, free) == (430, 400, 30)
    assert len(list(await db.scalars(select(UserCredit)))) == 1


async def test_bonus_expiry_is_none_when_days_is_zero(db):
    """만료 정책이 정해지기 전까지 만료일을 지어내지 않는다."""
    mid = await _member(db)
    await grant_credits(db, member_id=mid, paid=0, bonus=30, bonus_expire_days=0)

    lot = await db.scalar(select(CreditLot).where(CreditLot.credit_type == LOT_FREE))
    assert lot.expires_at is None


async def test_bonus_expiry_is_set_when_days_given(db):
    mid = await _member(db)
    await grant_credits(db, member_id=mid, paid=0, bonus=30, bonus_expire_days=90)

    lot = await db.scalar(select(CreditLot).where(CreditLot.credit_type == LOT_FREE))
    assert lot.expires_at is not None


async def test_grant_rejects_negative_and_empty(db):
    mid = await _member(db)
    with pytest.raises(ValueError):
        await grant_credits(db, member_id=mid, paid=-1, bonus=0)
    with pytest.raises(ValueError):
        await grant_credits(db, member_id=mid, paid=0, bonus=0)


async def test_revoke_returns_full_amount_when_nothing_spent(db):
    mid = await _member(db)
    await grant_credits(db, member_id=mid, paid=300, bonus=30)

    history, took_paid, took_bonus = await revoke_credits(
        db, member_id=mid, paid=300, bonus=30
    )
    assert (took_paid, took_bonus) == (300, 30)
    assert await get_balance(db, mid) == (0, 0, 0)
    assert history.change_amount == -330
    assert history.transaction_type == "환불"


async def test_revoke_clamps_at_zero_when_credits_already_spent(db):
    """이미 쓴 크레딧은 회수할 수 없다. 잔액을 음수로 만들지 않는다."""
    mid = await _member(db)
    await grant_credits(db, member_id=mid, paid=300, bonus=0)

    # 250개를 썼다고 치고 lot·잔액을 직접 깎는다(소비 경로는 아직 없다).
    lot = await db.scalar(select(CreditLot))
    lot.remaining_amount = 50
    user_credit = await db.scalar(select(UserCredit))
    user_credit.paid_credit = 50
    user_credit.total_credit = 50
    await db.flush()

    _history, took_paid, _ = await revoke_credits(db, member_id=mid, paid=300, bonus=0)
    assert took_paid == 50
    assert await get_balance(db, mid) == (0, 0, 0)


async def test_revoke_with_nothing_left_writes_no_history(db):
    mid = await _member(db)
    await grant_credits(db, member_id=mid, paid=300, bonus=0)
    await revoke_credits(db, member_id=mid, paid=300, bonus=0)

    history, took_paid, took_bonus = await revoke_credits(
        db, member_id=mid, paid=300, bonus=0
    )
    assert history is None
    assert (took_paid, took_bonus) == (0, 0)


async def test_revoke_drains_newest_lot_first(db):
    """환불은 방금 산 것을 무르는 일이므로 늦게 받은 lot 부터 깎는다."""
    mid = await _member(db)
    await grant_credits(db, member_id=mid, paid=100, bonus=0)
    await grant_credits(db, member_id=mid, paid=200, bonus=0)

    await revoke_credits(db, member_id=mid, paid=200, bonus=0)

    lots = list(await db.scalars(select(CreditLot).order_by(CreditLot.id)))
    assert [lot.remaining_amount for lot in lots] == [100, 0]


def _naive(moment):
    """SQLite 는 tz 를 떼고 돌려준다. 비교할 때만 맞춘다."""
    return moment.replace(tzinfo=None)


async def test_paid_expiry_is_none_when_months_is_zero(db):
    """정책 값을 넘기지 않으면 유상 크레딧에 기한을 지어내지 않는다."""
    mid = await _member(db)
    await grant_credits(db, member_id=mid, paid=300, bonus=0)

    lot = await db.scalar(select(CreditLot).where(CreditLot.credit_type == LOT_PAID))
    assert lot.expires_at is None


@pytest.mark.parametrize(
    ("bought", "expires"),
    [
        (datetime(2026, 10, 2, 9, 30, tzinfo=timezone.utc), datetime(2027, 10, 2, 9, 30)),
        # 윤일을 건너는 1년은 366일이다. 365일을 더하면 고지한 날보다 하루 먼저 끝난다.
        (datetime(2027, 3, 1, 0, 0, tzinfo=timezone.utc), datetime(2028, 3, 1, 0, 0)),
        # 다음 해에 같은 날이 없으면 그 달 말일.
        (datetime(2028, 2, 29, 12, 0, tzinfo=timezone.utc), datetime(2029, 2, 28, 12, 0)),
    ],
)
async def test_paid_expiry_is_one_calendar_year_after_payment(db, bought, expires):
    mid = await _member(db)
    await grant_credits(
        db, member_id=mid, paid=300, bonus=30, paid_expire_months=12, now=bought
    )

    paid = await db.scalar(select(CreditLot).where(CreditLot.credit_type == LOT_PAID))
    free = await db.scalar(select(CreditLot).where(CreditLot.credit_type == LOT_FREE))
    assert _naive(paid.expires_at) == expires
    assert free.expires_at is None, "유상 기한이 무상 lot 으로 번졌다"


async def test_expired_paid_credits_leave_the_balance_and_the_ledger(db):
    mid = await _member(db)
    bought = datetime(2026, 10, 2, tzinfo=timezone.utc)
    await grant_credits(
        db, member_id=mid, paid=300, bonus=30, paid_expire_months=12, now=bought
    )

    _, before = await settle_expired_credits(
        db, member_id=mid, now=datetime(2027, 10, 1, 23, 59, tzinfo=timezone.utc)
    )
    assert before is None, "1년이 되기 전에 소멸했다"
    assert await get_balance(db, mid) == (330, 300, 30)

    _, history = await settle_expired_credits(
        db, member_id=mid, now=datetime(2027, 10, 2, tzinfo=timezone.utc)
    )
    assert await get_balance(db, mid) == (30, 0, 30)
    assert history.transaction_type == "만료"
    assert (history.change_amount, history.paid_amount, history.free_amount) == (-300, -300, 0)
    assert (history.paid_balance_after, history.free_balance_after) == (0, 30)
    lot = await db.scalar(select(CreditLot).where(CreditLot.credit_type == LOT_PAID))
    assert lot.remaining_amount == 0


async def test_paid_credits_bought_without_expiry_never_expire(db):
    """유효기간을 고지하기 전에 판 크레딧에는 사후에 기한을 씌우지 않는다."""
    mid = await _member(db)
    await grant_credits(
        db, member_id=mid, paid=100, bonus=0, now=datetime(2026, 9, 19, tzinfo=timezone.utc)
    )

    _, history = await settle_expired_credits(
        db, member_id=mid, now=datetime(2036, 1, 1, tzinfo=timezone.utc)
    )
    assert history is None
    assert await get_balance(db, mid) == (100, 100, 0)


async def test_expired_paid_credits_cannot_be_spent(db):
    mid = await _member(db)
    bought = datetime(2026, 10, 2, tzinfo=timezone.utc)
    await grant_credits(db, member_id=mid, paid=100, bonus=0, paid_expire_months=12, now=bought)

    with pytest.raises(InsufficientCredit):
        await spend_credits(
            db, member_id=mid, amount=10, now=datetime(2027, 10, 3, tzinfo=timezone.utc)
        )
    assert await get_balance(db, mid) == (0, 0, 0)


async def test_spend_uses_paid_credits_that_expire_first(db):
    """기한이 있는 유상을 기한 없는 유상보다 먼저 쓴다 — 소멸로 잃는 몫을 줄인다."""
    mid = await _member(db)
    base = datetime(2026, 10, 2, tzinfo=timezone.utc)
    await grant_credits(db, member_id=mid, paid=100, bonus=0, now=base)
    await grant_credits(db, member_id=mid, paid=100, bonus=0, paid_expire_months=12, now=base)

    await spend_credits(db, member_id=mid, amount=60, now=base)

    lots = list(await db.scalars(select(CreditLot).order_by(CreditLot.id)))
    assert [lot.remaining_amount for lot in lots] == [100, 40]
