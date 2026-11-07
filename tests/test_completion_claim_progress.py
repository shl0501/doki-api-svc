"""Only settlement progress drains again; duplicates and deferrals rest."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import ChatRunFinalization as Run
from app.services.character import chat_svc_lifecycle as transport
from app.services.conversation import finalization as f, finalization_lifecycle as lifecycle
from app.services.conversation import finalization_worker as worker
from app.services.conversation.finalization_lifecycle import CompletionProgress
from tests.test_call_lifecycle_commands import NOW, completion_for, prepared
from tests.chat_clients import make_chat

pytestmark = pytest.mark.asyncio


async def applied_run(db, db_session_factory, monkeypatch):
    """A completion that has already been applied once, exactly as redelivered."""
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    monkeypatch.setattr(worker, "now", lambda: NOW)
    assert await lifecycle.receive_completion(db, event=event, now=NOW)
    await db.commit()
    assert (
        await lifecycle._process_completion(make_chat(), db_session_factory, event)
        is CompletionProgress.ADVANCED
    )
    return identity, event


async def test_redelivered_applied_result_is_a_duplicate_not_progress(
    db, db_session_factory, monkeypatch
):
    identity, event = await applied_run(db, db_session_factory, monkeypatch)
    again = event.model_copy(update={"claimToken": uuid4()})

    progress = await lifecycle._process_completion(make_chat(), db_session_factory, again)

    assert progress is CompletionProgress.DUPLICATE
    assert not progress
    db.expire_all()
    row = await db.get(Run, identity.run_id)
    # The ACK token still advances; only the drain decision changed.
    assert row.lifecycle_ack_pending_token == again.claimToken
    assert row.lifecycle_acknowledged_at is None


async def test_duplicate_only_redelivery_lets_the_consumer_rest(
    db, db_session_factory, monkeypatch
):
    _, event = await applied_run(db, db_session_factory, monkeypatch)
    deliveries = 0
    slept = []

    async def claim_completions(chat, *, limit):
        nonlocal deliveries
        deliveries += 1
        return (event.model_copy(update={"claimToken": uuid4()}),)

    async def sleep(seconds):
        slept.append(seconds)
        if len(slept) >= 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(transport, "claim_completions", claim_completions)
    monkeypatch.setattr(lifecycle.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await lifecycle.consume_completions(make_chat(), db_session_factory, poll_seconds=0.25)

    # Every pass rested for the full poll interval instead of draining again.
    assert slept == [0.25, 0.25, 0.25]
    assert deliveries == 3


async def test_a_missing_turn_defers_with_a_durable_due_and_no_remote_release(
    db, db_session_factory, monkeypatch
):
    from app.config import get_settings

    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    monkeypatch.setattr(worker, "now", lambda: NOW)
    monkeypatch.setattr(get_settings(), "chat_event_driven_recovery_enabled", False)

    async def unfinished(chat, session_factory, claim, **kwargs):
        from app.services.chat_stream.reconcile_schedule import SweepResult

        return SweepResult(unfinished=True, next_due=NOW + timedelta(seconds=30))

    async def refuse(*args, **kwargs):
        pytest.fail("a durably received completion must not be remotely released")

    monkeypatch.setattr(worker, "_completed_turns_available", unfinished)
    monkeypatch.setattr(transport, "release_references", refuse)
    assert await lifecycle.receive_completion(db, event=event, now=NOW)
    await db.commit()

    progress = await lifecycle._process_completion(make_chat(), db_session_factory, event)

    assert progress is CompletionProgress.DEFERRED and not progress
    db.expire_all()
    row = await db.get(Run, identity.run_id)
    assert row.last_error_code == "GENERATION_PENDING"
    assert f._utc(row.available_at) == NOW + timedelta(seconds=30)
    assert row.lifecycle_completion_payload is not None


async def test_claiming_leases_one_owner_and_skips_ineligible_rows(
    db, db_session_factory, monkeypatch
):
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    monkeypatch.setattr(worker, "now", lambda: NOW)
    assert await lifecycle.receive_completion(db, event=event, now=NOW)
    await db.commit()

    claimed = await lifecycle.claim_due_completions(db, now=NOW, lease_seconds=90, limit=1)
    await db.commit()

    assert len(claimed) == 1
    assert claimed[0].event.resultDigest == event.resultDigest
    assert claimed[0].claim.identity.run_id == identity.run_id
    # A live lease is not reclaimed before it expires.
    assert await lifecycle.claim_due_completions(db, now=NOW + timedelta(seconds=1), lease_seconds=90) == ()
    # An expired lease is recoverable and records the version it observed.
    again = await lifecycle.claim_due_completions(
        db, now=NOW + timedelta(seconds=91), lease_seconds=90
    )
    assert len(again) == 1
    assert again[0].claim.lease_token != claimed[0].claim.lease_token
    assert again[0].claim.attempt_count == claimed[0].claim.attempt_count + 1


async def test_claiming_rejects_naive_time_and_out_of_range_batches(db):
    from datetime import datetime

    with pytest.raises(ValueError):
        await lifecycle.claim_due_completions(db, now=datetime(2035, 1, 1), lease_seconds=90)
    for limit in (0, 21):
        with pytest.raises(ValueError):
            await lifecycle.claim_due_completions(db, now=NOW, lease_seconds=90, limit=limit)


async def test_applied_and_future_due_rows_are_never_claimed(
    db, db_session_factory, monkeypatch
):
    identity, event = await applied_run(db, db_session_factory, monkeypatch)

    assert await lifecycle.claim_due_completions(db, now=NOW, lease_seconds=90) == ()

    db.expire_all()
    row = await db.get(Run, identity.run_id)
    row.lifecycle_applied_at = None
    row.lifecycle_result_digest = None
    row.lifecycle_completion_payload = event.model_dump(mode="json")
    row.state = "pending"
    row.last_error_code = "GENERATION_PENDING"
    row.available_at = NOW + timedelta(seconds=60)
    await db.commit()

    assert await lifecycle.claim_due_completions(db, now=NOW, lease_seconds=90) == ()
    assert len(await lifecycle.claim_due_completions(db, now=NOW + timedelta(seconds=60), lease_seconds=90)) == 1


async def test_completion_wake_does_not_wake_the_dispatch_loop():
    runner = worker.FinalizationWorker(None, make_chat())
    runner.wake_completions()
    assert runner.completion_revision == 1
    assert not runner._wake.is_set()


async def test_work_committed_elsewhere_is_found_without_any_notification(
    db, db_session_factory, monkeypatch
):
    """A lost or absent wake must still be recovered by the finite due scan."""
    identity, _, _, body = await prepared(db)
    event = await completion_for(db, identity, body)
    monkeypatch.setattr(worker, "now", lambda: NOW)
    assert await lifecycle.receive_completion(db, event=event, now=NOW)
    await db.commit()
    slept = []

    async def claim_completions(chat, *, limit):
        pytest.fail("locally due work must not require a remote claim")

    async def sleep(seconds):
        slept.append(seconds)
        raise asyncio.CancelledError

    monkeypatch.setattr(transport, "claim_completions", claim_completions)
    monkeypatch.setattr(lifecycle.asyncio, "sleep", sleep)
    with pytest.raises(asyncio.CancelledError):
        await lifecycle.consume_completions(make_chat(), db_session_factory, poll_seconds=0.25)

    # The pass advanced the run, so it drained again immediately.
    assert slept == [0]
    db.expire_all()
    row = await db.get(Run, identity.run_id)
    assert row.state == "succeeded" and row.lifecycle_applied_at is not None


async def test_a_receipt_that_changes_no_readiness_wakes_nobody(db):
    identity, _, _, body = await prepared(db)

    assert await f.wake_ready_completion(db, run_id=identity.run_id) is False
    assert f.ready_completions(db) == frozenset()


async def test_a_ready_completion_reports_itself_even_when_already_due(db):
    identity, _, _, body = await prepared(db)
    row = await db.get(Run, identity.run_id)
    row.state = "pending"
    row.last_error_code = "GENERATION_PENDING"
    row.available_at = NOW - timedelta(seconds=5)
    await db.flush()

    assert await f.wake_ready_completion(db, run_id=identity.run_id) is True
    # Already due is still ready: the earlier notification may have been lost.
    assert f.ready_completions(db) == frozenset({identity.run_id})
    assert f.ready_completions(db) == frozenset()
