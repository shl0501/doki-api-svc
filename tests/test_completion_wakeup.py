import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from app.services.character import chat_svc_events as transport
from app.services.conversation import finalization_worker as worker
from app.services.conversation.run_event_consumer import consume_once
from tests.test_run_event_application import maker, seed_event
from tests.chat_clients import make_chat


async def test_completion_wake_coalesces_and_retains_signal_during_work():
    runner = worker.FinalizationWorker(None, make_chat())
    revision = runner.completion_revision
    for _ in range(100):
        runner.wake_completions()
    await asyncio.wait_for(runner.wait_for_completion_change(revision, 60), .1)
    # A completion wake belongs to the completion consumers alone. The dispatch
    # loop keeps its own wake, so redelivery that only refreshes an ACK token
    # can no longer spin it.
    assert not runner._wake.is_set()
    # Consuming the revision restores the finite polling fallback.
    await runner.wait_for_completion_change(runner.completion_revision, .001)


async def test_completion_wake_broadcasts_to_fixed_consumers():
    runner = worker.FinalizationWorker(None, make_chat())
    revision = runner.completion_revision
    waiters = [asyncio.create_task(runner.wait_for_completion_change(revision, 60))
               for _ in range(2)]
    await asyncio.sleep(0)
    runner.wake_completions()
    await asyncio.wait_for(asyncio.gather(*waiters), .1)


async def test_receipt_wakes_only_after_commit_and_not_duplicate(maker, monkeypatch):
    _, payload = await seed_event(maker)
    calls = []
    runner = worker.FinalizationWorker(maker, make_chat())
    monkeypatch.setattr(worker, '_worker_for', lambda factory: runner)
    original = runner.wake_completions
    def wake():
        calls.append('wake')
        original()
    monkeypatch.setattr(runner, 'wake_completions', wake)
    claim = transport.ClaimedRunEvent(transport.RunEventV1.parse(payload), str(uuid4()),
                                     datetime.now(UTC) + timedelta(seconds=120))
    async def claims(chat, *, limit):
        return [claim]
    monkeypatch.setattr(transport, 'claim_events', claims)
    from sqlalchemy import event
    from sqlalchemy.orm import Session
    def committed(session):
        calls.append('commit')
    event.listen(Session, 'after_commit', committed)
    try:
        await consume_once(make_chat(), maker, limit=1)
        assert calls == ['commit', 'wake']
        await consume_once(make_chat(), maker, limit=1)
        assert calls == ['commit', 'wake', 'commit']
    finally:
        event.remove(Session, 'after_commit', committed)


async def test_failed_commit_never_wakes(maker, monkeypatch):
    import pytest
    from sqlalchemy import event
    from sqlalchemy.orm import Session
    _, payload = await seed_event(maker)
    runner = worker.FinalizationWorker(maker, make_chat())
    monkeypatch.setattr(worker, '_worker_for', lambda factory: runner)
    claim = transport.ClaimedRunEvent(transport.RunEventV1.parse(payload), str(uuid4()),
                                     datetime.now(UTC) + timedelta(seconds=120))
    async def claims(chat, *, limit):
        return [claim]
    monkeypatch.setattr(transport, 'claim_events', claims)
    def fail(session):
        raise RuntimeError('commit unavailable')
    event.listen(Session, 'before_commit', fail)
    try:
        with pytest.raises(RuntimeError, match='commit unavailable'):
            await consume_once(make_chat(), maker, limit=1)
        assert runner.completion_revision == 0
        assert not runner._wake.is_set()
    finally:
        event.remove(Session, 'before_commit', fail)


async def test_completion_poll_fallback_and_observer_only_role():
    runner = worker.FinalizationWorker(None, make_chat(), control_enabled=False)
    runner.wake_completions()
    assert runner.completion_revision == 0
    assert not runner._wake.is_set()
    # No signal is required for periodic retries after remote available_at.
    await asyncio.wait_for(runner.wait_for_completion_change(0, .001), .1)
