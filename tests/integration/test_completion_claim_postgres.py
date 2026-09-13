"""Dedicated disposable PostgreSQL only; never uses the application DATABASE_URL."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models import ChatRunFinalization as Run
from app.services.conversation import finalization as f, finalization_lifecycle as lifecycle
from app.services.conversation.finalization_types import RunIdentity
from tests.integration.test_call_finalization_postgres import pg_factory as pg_factory
from tests.test_call_lifecycle_commands import NOW, completion_for, prepared

pytestmark = pytest.mark.asyncio


async def received(factory, *, extra_runs=()):
    async with factory() as db:
        identity, _, _, body = await prepared(db)
        event = await completion_for(db, identity, body)
        assert await lifecycle.receive_completion(db, event=event, now=NOW)
        events = {identity.run_id: event}
        for run_id in extra_runs:
            other = RunIdentity(
                run_id, identity.member_id, identity.character_id,
                identity.stage_uid, identity.affinity_base,
            )
            await f.register_run(db, identity=other)
            await f.request_run(db, run_id=run_id, force=True)
            claim = await f.claim_due(db, now=NOW + timedelta(seconds=1), lease_seconds=90)
            assert claim.identity.run_id == run_id
            other_body = await lifecycle.prepare_command(
                db, claim=claim, command_kind="FINALIZE", now=NOW + timedelta(seconds=2)
            )
            second = await completion_for(db, claim.identity, other_body)
            assert await lifecycle.receive_completion(db, event=second, now=NOW)
            events[run_id] = second
        await db.commit()
    return identity, events


async def test_four_consumers_leave_one_lease_owner_per_due_run(pg_factory):
    identity, events = await received(pg_factory, extra_runs=("run-B",))
    now = datetime.now(timezone.utc)
    started = asyncio.Barrier(4)

    async def consumer():
        async with pg_factory() as db:
            await started.wait()
            claimed = await lifecycle.claim_due_completions(
                db, now=now, lease_seconds=90, limit=1
            )
            await db.commit()
            return claimed

    batches = await asyncio.gather(*(consumer() for _ in range(4)))

    claimed = [item for batch in batches for item in batch]
    owners = [item.claim.identity.run_id for item in claimed]
    # Each due run is leased exactly once, and the second run still progresses.
    assert sorted(owners) == sorted(events)
    assert len({item.claim.lease_token for item in claimed}) == len(owners)
    async with pg_factory() as db:
        states = dict(
            (await db.execute(select(Run.run_id, Run.state))).all()
        )
    assert set(states.values()) == {"running"}


async def test_a_live_lease_is_never_taken_from_its_owner(pg_factory):
    identity, _ = await received(pg_factory)
    now = datetime.now(timezone.utc)
    async with pg_factory() as owner:
        held = await lifecycle.claim_due_completions(owner, now=now, lease_seconds=90, limit=1)
        assert len(held) == 1
        await owner.commit()
        async with pg_factory() as other:
            assert await asyncio.wait_for(
                lifecycle.claim_due_completions(other, now=now, lease_seconds=90, limit=1),
                timeout=5,
            ) == ()
            await other.rollback()


async def test_an_uncommitted_claim_is_skipped_instead_of_blocking(pg_factory):
    """SKIP LOCKED is what keeps a second consumer from queueing on the first."""
    identity, events = await received(pg_factory, extra_runs=("run-B",))
    now = datetime.now(timezone.utc)
    async with pg_factory() as holder:
        first = await lifecycle.claim_due_completions(holder, now=now, lease_seconds=90, limit=1)
        assert len(first) == 1
        async with pg_factory() as other:
            second = await asyncio.wait_for(
                lifecycle.claim_due_completions(other, now=now, lease_seconds=90, limit=1),
                timeout=5,
            )
            assert len(second) == 1
            assert second[0].claim.identity.run_id != first[0].claim.identity.run_id
            await other.commit()
        await holder.commit()


async def test_an_expired_lease_is_recovered_with_its_observed_version(pg_factory):
    identity, _ = await received(pg_factory)
    now = datetime.now(timezone.utc)
    async with pg_factory() as db:
        first = await lifecycle.claim_due_completions(db, now=now, lease_seconds=1, limit=1)
        await db.commit()
    async with pg_factory() as db:
        await f.request_run(db, run_id=identity.run_id, force=False, turn_no=5)
        # Expire the lease by its stored deadline instead of waiting for one.
        row = await db.get(Run, identity.run_id)
        row.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        await db.commit()
    async with pg_factory() as db:
        again = await lifecycle.claim_due_completions(
            db, now=now + timedelta(seconds=2), lease_seconds=90, limit=1
        )
        await db.commit()
    assert len(again) == 1
    assert again[0].claim.lease_token != first[0].claim.lease_token
    assert again[0].claim.claimed_version > first[0].claim.claimed_version


async def test_batches_stay_ordered_and_bounded(pg_factory):
    identity, events = await received(pg_factory, extra_runs=("run-B", "run-C"))
    now = datetime.now(timezone.utc)
    async with pg_factory() as db:
        claimed = await lifecycle.claim_due_completions(db, now=now, lease_seconds=90, limit=20)
        await db.commit()
    assert len(claimed) == len(events)
    run_ids = [item.claim.identity.run_id for item in claimed]
    assert run_ids == sorted(run_ids)
