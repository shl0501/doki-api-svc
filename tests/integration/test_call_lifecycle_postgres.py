"""Cross-connection lifecycle delivery/application fencing on disposable PostgreSQL."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, update

from app.models import ChatRunFinalization, ChattingHistory, MemberStageSettlement
from app.services.conversation import finalization as f
from app.services.conversation import finalization_lifecycle as lifecycle
from tests.integration.test_call_finalization_postgres import pg_factory as _pg_factory
from tests.test_call_lifecycle_commands import prepared, completion_for

pytestmark = pytest.mark.asyncio
pg_factory = _pg_factory


async def setup(factory):
    async with factory() as db:
        identity, call, _, body = await prepared(db)
        event = await completion_for(db, identity, body)
        await db.commit()
        return identity, call.id, event


async def claim(factory, event):
    async with factory() as db:
        value = await lifecycle.claim_completion(
            db, event=event, now=datetime.now(timezone.utc), lease_seconds=120
        )
        await db.commit()
        return value


async def test_independent_consumers_cannot_apply_same_completion_twice(pg_factory):
    identity, call_id, event = await setup(pg_factory)
    claims = await asyncio.gather(*(claim(pg_factory, event) for _ in range(4)))
    assert sum(value is not None for value, _ in claims) == 1
    winner = next(value for value, _ in claims if value is not None)
    async with pg_factory() as db:
        assert (
            await lifecycle.apply_completion(
                db, claim=winner, event=event, now=datetime.now(timezone.utc)
            )
            == "succeeded"
        )
        await db.commit()
    assert await claim(pg_factory, event) == (None, True)
    async with pg_factory() as db:
        assert (
            await db.scalar(select(func.count()).select_from(MemberStageSettlement))
            == 1
        )
        assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 1
        assert (await f.read_call_state(db, call_id=call_id)).completed


async def test_expired_completion_lease_fences_old_applier(pg_factory):
    identity, _, event = await setup(pg_factory)
    old, _ = await claim(pg_factory, event)
    async with pg_factory() as db:
        await db.execute(
            update(ChatRunFinalization)
            .where(ChatRunFinalization.run_id == identity.run_id)
            .values(lease_until=datetime.now(timezone.utc) - timedelta(seconds=1))
        )
        await db.commit()
    new, _ = await claim(pg_factory, event)
    assert new is not None and new.lease_token != old.lease_token
    async with pg_factory() as db:
        assert (
            await lifecycle.apply_completion(
                db, claim=old, event=event, now=datetime.now(timezone.utc)
            )
            == "lease_lost"
        )
        await db.commit()
    async with pg_factory() as db:
        assert (
            await lifecycle.apply_completion(
                db, claim=new, event=event, now=datetime.now(timezone.utc)
            )
            == "succeeded"
        )
        await db.commit()
        assert (
            await db.scalar(select(func.count()).select_from(MemberStageSettlement))
            == 1
        )


async def test_transaction_failure_rolls_back_business_effect_and_inbox_together(
    pg_factory,
):
    identity, _, event = await setup(pg_factory)
    current, _ = await claim(pg_factory, event)
    async with pg_factory() as db:
        assert (
            await lifecycle.apply_completion(
                db, claim=current, event=event, now=datetime.now(timezone.utc)
            )
            == "succeeded"
        )
        await db.rollback()  # a crash before commit leaves neither side visible
    async with pg_factory() as db:
        assert (
            await db.scalar(select(func.count()).select_from(MemberStageSettlement))
            == 0
        )
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert (
            row.lifecycle_applied_at is None and row.lifecycle_ack_pending_token is None
        )
        assert (
            await lifecycle.apply_completion(
                db, claim=current, event=event, now=datetime.now(timezone.utc)
            )
            == "succeeded"
        )
        await db.commit()
    assert await claim(pg_factory, event) == (None, True)


async def test_completion_waiting_for_call_does_not_hold_run_lock(pg_factory):
    import sqlalchemy as sa
    from app.models import VideoChatting

    identity, call_id, event = await setup(pg_factory)
    current, _ = await claim(pg_factory, event)
    reached_call_lock = asyncio.Event()
    engine = pg_factory.kw["bind"]

    def before_execute(_conn, _cursor, statement, _params, _context, _many):
        if "FROM video_chatting" in statement and "FOR UPDATE" in statement:
            reached_call_lock.set()

    async with pg_factory() as blocker:
        await blocker.scalar(
            select(VideoChatting).where(VideoChatting.id == call_id).with_for_update()
        )
        sa.event.listen(engine.sync_engine, "before_cursor_execute", before_execute)

        async def apply():
            async with pg_factory() as db:
                result = await lifecycle.apply_completion(
                    db, claim=current, event=event, now=datetime.now(timezone.utc)
                )
                await db.commit()
                return result

        task = asyncio.create_task(apply())
        try:
            await asyncio.wait_for(reached_call_lock.wait(), 2)
            async with pg_factory() as probe:
                # A worker claiming a run must stay independent of a blocked call
                # writer; taking the run first introduces the reverse lock edge.
                assert (
                    await probe.scalar(
                        select(ChatRunFinalization.run_id)
                        .where(ChatRunFinalization.run_id == identity.run_id)
                        .with_for_update(nowait=True)
                    )
                    == identity.run_id
                )
        finally:
            sa.event.remove(engine.sync_engine, "before_cursor_execute", before_execute)
            await blocker.rollback()
            await asyncio.wait_for(task, 3)
