from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.models.credit.credit_history import CreditHistory
from app.models.credit.user_credit import UserCredit
from app.models.member.member import Member
from scripts import grant_compensation as gc


async def _members(factory, *statuses):
    async with factory() as db:
        rows = [Member(status=s) for s in statuses]
        db.add_all(rows)
        await db.commit()
        return [m.id for m in rows]


async def _free(factory, member_id):
    async with factory() as db:
        return await db.scalar(
            select(UserCredit.free_credit).where(UserCredit.user_id == member_id)
        )


@pytest.mark.asyncio
async def test_dry_run_counts_members_and_writes_nothing(db_session_factory):
    await _members(db_session_factory, "active", "active", "guest")

    report = await gc.run(db_session_factory, execute=False)

    assert (report.targets, report.granted) == (2, 0)
    async with db_session_factory() as db:
        assert await db.scalar(select(func.count()).select_from(CreditHistory)) == 0


@pytest.mark.asyncio
async def test_execute_grants_once_and_skips_guests(db_session_factory):
    active, other, guest = await _members(db_session_factory, "active", "active", "guest")

    first = await gc.run(db_session_factory, execute=True)
    second = await gc.run(db_session_factory, execute=True)

    assert (first.granted, first.failed) == (2, 0)
    assert (second.already, second.granted) == (2, 0)
    assert await _free(db_session_factory, active) == gc.AMOUNT
    assert await _free(db_session_factory, other) == gc.AMOUNT
    assert await _free(db_session_factory, guest) is None
    async with db_session_factory() as db:
        history = await db.scalar(
            select(CreditHistory).where(CreditHistory.member_id == active)
        )
    assert history.reason == gc.REASON
    assert history.transaction_type == gc.TX_TYPE
    assert history.idempotency_key == gc.IDEMPOTENCY_KEY


@pytest.mark.asyncio
async def test_members_joining_after_cutoff_are_not_targets(db_session_factory):
    (member_id,) = await _members(db_session_factory, "active")
    cutoff = datetime.now(timezone.utc) - timedelta(days=1)

    report = await gc.run(db_session_factory, execute=True, cutoff=cutoff)

    assert report.targets == 0
    assert await _free(db_session_factory, member_id) is None
