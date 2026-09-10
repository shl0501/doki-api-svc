"""Observer rejection preserves durable work and reports retryable backpressure."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.config import get_settings
from app.models import (
    CallFinalizationIntent,
    Character,
    ChatRunFinalization,
    ChatStreamTurn,
    ChattingHistory,
    VideoChatting,
)
from app.services.character import chat_svc
from app.services.chat_stream.capacity import StreamCapacity
from app.services.conversation import call_session as s, finalization_worker as w
from tests.finalization_helpers import stub_run_identity
from tests.routes.test_conversations_api import _auth
from tests.services.test_call_finalization import NOW, seed
from tests.services.test_call_session import unbound
from tests.test_conversation_stream_api import FakeUpstream, _request, _stream_app

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def remote_identity(monkeypatch):
    stub_run_identity(monkeypatch)


def observer_worker(monkeypatch, factory):
    # Exercise the real admission counter without starting an unrelated runner.
    worker = w.FinalizationWorker(factory)
    monkeypatch.setattr(w, "_worker_for", lambda _: worker)
    monkeypatch.setattr(get_settings(), "call_finalization_max_observers", 1)
    return worker


async def intent_snapshot(factory, call_id):
    async with factory() as db:
        intent = await db.get(CallFinalizationIntent, call_id)
        return {
            column.name: getattr(intent, column.name)
            for column in CallFinalizationIntent.__table__.columns
        }


async def settle(factory, f, identity):
    async with factory() as db:
        claim = await f.claim_due(db, now=NOW, lease_seconds=90)
        assert claim is not None
        assert await f.ingest_settlement(
            db,
            claim=claim,
            remote=chat_svc.Settlement(
                True, {"familiarity": 14}, ("GOOD",), "done",
                identity.run_id, identity.stage_uid,
            ),
            now=NOW,
        ) == "succeeded"
        await db.commit()


async def test_opening_observer_rejection_is_capacity_and_preserves_session_claim(
    db, db_session_factory, monkeypatch,
):
    _, identity, call, request = await unbound(db)
    character = await db.get(Character, identity.character_id)
    character.chat_enabled = True
    await s.prepare_call_session_request(db, call_id=call.id, request=request)
    claim = await s.claim_due_call_session(db, now=NOW, lease_seconds=90)
    assert claim is not None
    await db.commit()
    before = await intent_snapshot(db_session_factory, call.id)

    capacity = StreamCapacity(limit=1)
    upstream = FakeUpstream([])
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity,
        session_factory=db_session_factory, member_id=identity.member_id,
    )
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", db_session_factory)
    monkeypatch.setattr(chat_svc, "_rest", lambda: SimpleNamespace(configured=True))
    worker = observer_worker(monkeypatch, db_session_factory)
    try:
        async with worker.observe("other-call"):
            response = await _request(
                app, "POST",
                f"/api/v1/conversations/{identity.character_id}/opening:stream",
                json={},
            )
            assert response.status_code == 503
            assert response.json() == {"detail": {
                "code": "CHAT_STREAM_CAPACITY_EXCEEDED", "retryable": True,
            }}
            assert response.headers["retry-after"] == "1"
            assert "x-chat-turn-id" not in response.headers
            assert capacity.active == 0
            assert worker._observer_count == 1
            assert await intent_snapshot(db_session_factory, call.id) == before
            async with db_session_factory() as check:
                assert await check.scalar(select(func.count()).select_from(ChatStreamTurn)) == 0
                assert await check.scalar(select(func.count()).select_from(ChattingHistory)) == 0
            assert upstream.message_calls == upstream.events_calls == []

        # The same durable claim can still bind; observation did not cancel it or
        # allocate another session request/key after its response was rejected.
        async with db_session_factory() as recovery:
            assert await s.finish_call_session_bind(
                recovery, claim=claim, identity=identity, now=NOW,
            )
            await recovery.commit()
        assert await w.wait_for_call_session(
            db_session_factory, member_id=identity.member_id,
            character_id=identity.character_id, call_id=call.id, timeout_seconds=1,
        ) == identity.run_id
        after = await intent_snapshot(db_session_factory, call.id)
        assert after["session_request"] == before["session_request"]
        assert after["session_idempotency_key"] == before["session_idempotency_key"]
        assert after["session_attempt_count"] == before["session_attempt_count"]
        assert worker._observer_count == 0 and worker.observations == {}
    finally:
        settings.cache_clear()


async def test_pending_pair_capacity_is_distinct_from_timeout(
    db, db_session_factory, monkeypatch,
):
    f, identity, call = await seed(db)
    await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=NOW)
    await db.commit()
    before = await intent_snapshot(db_session_factory, call.id)
    worker = observer_worker(monkeypatch, db_session_factory)
    async with worker.observe("other-call"):
        with pytest.raises(HTTPException) as error:
            await w.wait_for_pair(
                db_session_factory, member_id=identity.member_id,
                character_id=identity.character_id, timeout_seconds=1,
            )
        assert error.value.status_code == 503
        assert error.value.detail == {
            "code": "CHAT_STREAM_CAPACITY_EXCEEDED", "retryable": True,
        }
        assert error.value.headers == {"Retry-After": "1"}
        assert await intent_snapshot(db_session_factory, call.id) == before
        assert worker._observer_count == 1
    # A normal elapsed observation remains an unfinished result, not a cap error.
    assert not await w.wait_for_pair(
        db_session_factory, member_id=identity.member_id,
        character_id=identity.character_id, timeout_seconds=0.01,
    )
    assert worker._observer_count == 0 and worker.observations == {}


async def test_observer_metrics_keep_purpose_and_return_gauge_after_cancellation(
    db_session_factory, monkeypatch
):
    worker = observer_worker(monkeypatch, db_session_factory)
    entered = asyncio.Event()

    async def observe_until_cancelled():
        async with worker.observe("opaque-run", purpose="session"):
            entered.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(observe_until_cancelled())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert worker._observer_count == 0
    assert worker.observations == {}
    event = worker.observer_events[-1]
    assert event.purpose == "session"
    assert event.outcome == "cancelled"
    assert event.active == 0
    assert event.reason == "observer_cancelled"


@pytest.mark.parametrize("winner", ["session_bound", "session_closed", "pair", "end"])
async def test_observer_capacity_final_read_preserves_committed_winner(
    db, db_session_factory, monkeypatch, winner,
):
    if winner.startswith("session"):
        f, identity, call, request = await unbound(db)
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
        claim = await s.claim_due_call_session(db, now=NOW, lease_seconds=90)
    else:
        f, identity, call = await seed(db)
        await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=NOW)
    await db.commit()
    worker = observer_worker(monkeypatch, db_session_factory)
    observe = worker.observe

    @asynccontextmanager
    async def complete_before_admission(run_id, **kwargs):  # noqa: ARG001
        # The durable winner arrives after the waiter's first read, while the
        # observer slot is still held by another HTTP request.
        if winner.startswith("session"):
            async with db_session_factory() as completion:
                assert await s.finish_call_session_bind(
                    completion, claim=claim, identity=identity, now=NOW,
                )
                if winner == "session_closed":
                    await f.request_call_end(
                        completion, member_id=identity.member_id,
                        call_id=call.id, now=NOW,
                    )
                await completion.commit()
        else:
            await settle(db_session_factory, f, identity)
        async with observe(run_id) as observation:
            yield observation

    async with observe("other-call"):
        monkeypatch.setattr(worker, "observe", complete_before_admission)
        if winner.startswith("session"):
            if winner == "session_closed":
                with pytest.raises(HTTPException) as error:
                    await w.wait_for_call_session(
                        db_session_factory, member_id=identity.member_id,
                        character_id=identity.character_id, call_id=call.id,
                        timeout_seconds=1,
                    )
                assert error.value.status_code == 409
                assert error.value.detail["code"] == "CALL_FINALIZATION_IN_PROGRESS"
            else:
                assert await w.wait_for_call_session(
                    db_session_factory, member_id=identity.member_id,
                    character_id=identity.character_id, call_id=call.id,
                    timeout_seconds=1,
                ) == identity.run_id
        elif winner == "pair":
            assert await w.wait_for_pair(
                db_session_factory, member_id=identity.member_id,
                character_id=identity.character_id, timeout_seconds=1,
            )
        else:
            state = await w.wait_for_call_end(
                db_session_factory, member_id=identity.member_id,
                call_id=call.id, timeout_seconds=1,
            )
            assert state.completed and state.settlement.reason_codes == ("GOOD",)
        assert worker._observer_count == 1
    assert worker._observer_count == 0 and worker.observations == {}


async def test_end_observer_rejection_keeps_intent_and_later_returns_completed_200(
    db, db_session_factory, client, monkeypatch,
):
    f, identity, call = await seed(db)
    (await db.get(Character, identity.character_id)).chat_enabled = True
    await db.commit()
    worker = observer_worker(monkeypatch, db_session_factory)
    async with worker.observe("other-call"):
        response = await client.post(
            f"/api/v1/calls/{call.id}/end", headers=_auth(identity.member_id), json={},
        )
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "CHAT_SETTLEMENT_UNAVAILABLE"
        assert response.json()["detail"]["retryable"] is True
        assert response.headers["retry-after"] == "1"
        async with db_session_factory() as check:
            intent = await check.get(CallFinalizationIntent, call.id)
            assert intent.end_requested_at is not None and intent.completed_at is None
            assert intent.run_id == identity.run_id
            assert (await check.get(VideoChatting, call.id)).status == "active"
            run = await check.get(ChatRunFinalization, identity.run_id)
            assert run.force_finalize and run.settlement is None
            assert await check.scalar(select(func.count()).select_from(ChattingHistory)) == 0
        assert worker._observer_count == 1
    await settle(db_session_factory, f, identity)
    for _ in range(2):
        response = await client.post(
            f"/api/v1/calls/{call.id}/end", headers=_auth(identity.member_id), json={},
        )
        assert response.status_code == 200
        assert response.json()["status"] == "ended"
        assert response.json()["mission_cleared"] is True
    async with db_session_factory() as check:
        assert await check.scalar(select(func.count()).select_from(ChattingHistory)) == 1
    assert worker._observer_count == 0 and worker.observations == {}
