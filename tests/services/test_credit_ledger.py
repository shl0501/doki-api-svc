"""크레딧 적립·회수. 잔액·lot·내역 셋이 항상 서로 맞아야 한다."""

import pytest
from sqlalchemy import select

from app.models.credit.credit_history import CreditHistory
from app.models.credit.credit_lot import CreditLot
from app.models.credit.user_credit import UserCredit
from app.models.member.member import Member
from app.services.credit import (
    LOT_FREE,
    LOT_PAID,
    get_balance,
    grant_credits,
    revoke_credits,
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
