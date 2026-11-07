"""Concurrent observers are admitted; a waiting observer never blocks durable work."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from app.errors import DomainError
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
from tests.test_conversation_stream_api import _request, _stream_app
from tests.test_opening_stream import _OpeningUpstream, _stub_opening_result
from tests.chat_clients import make_chat, same_chat

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def remote_identity(monkeypatch):
    stub_run_identity(monkeypatch)


def observer_worker(monkeypatch, factory):
    # Exercise the real admission counter without starting an unrelated runner.
    worker = w.FinalizationWorker(factory, make_chat())
    monkeypatch.setattr(w, "_worker_for", lambda _: worker)
    return worker


async def wait_for_observers(worker, count):
    # The second admission happens after the request task gets scheduled.
    for _ in range(200):
        if worker._observer_count >= count:
            return True
        await asyncio.sleep(0.01)
    return False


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
                passed=True,
                affinity_score=14,
                affinity_target=60,
                reason_codes=("GOOD",),
                dialogue="done",
                run_id=identity.run_id,
                stage_uid=identity.stage_uid,
            ),
            now=NOW,
        ) == "succeeded"
        await db.commit()


def opening_frame(run_id):
    data = {
        "generationJobId": "job-1",
        "runId": run_id,
        "turnNo": 0,
        "attempt": 1,
        "executionMode": "inline",
        "segments": [{"segmentId": "segment-1", "text": "hello"}],
        "source": "pinned",
    }
    return b"id: 2\nevent: output_ready\ndata: " + json.dumps(data).encode() + b"\n\n"


async def test_opening_request_admits_past_an_existing_observer_and_preserves_session_claim(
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
    upstream = _OpeningUpstream([opening_frame(identity.run_id)])
    _stub_opening_result(monkeypatch, upstream, mode="inline")
    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity,
        session_factory=db_session_factory, member_id=identity.member_id,
    )
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", db_session_factory)
    app.state.clients.chat = same_chat(SimpleNamespace(configured=True))

    async def unknown_liveness(chat, member_id, run_id):
        return chat_svc.RunLiveness("unknown")

    # 오프닝 재생 차단(OPENING_ALREADY_PLAYED)은 run 스냅샷을 한 번 읽는다. 이 테스트는
    # 관측자 용량만 보므로 모른다(unknown)로 통과시킨다.
    monkeypatch.setattr(chat_svc, "run_liveness", unknown_liveness)
    monkeypatch.setattr(get_settings(), "chat_svc_turn_timeout_seconds", 2.0)
    worker = observer_worker(monkeypatch, db_session_factory)
    try:
        async with worker.observe("other-call", purpose="session"):
            pending = asyncio.create_task(_request(
                app, "POST",
                f"/api/v1/conversations/{identity.character_id}/opening:stream",
                json={},
            ))
            # Under the old cap of one the second observer was rejected with a 503.
            # It is admitted now, so the request waits instead of being turned away.
            assert await wait_for_observers(worker, 2)
            assert capacity.active == 0
            assert upstream.opening_calls == []
            assert await intent_snapshot(db_session_factory, call.id) == before
            async with db_session_factory() as check:
                assert await check.scalar(select(func.count()).select_from(ChatStreamTurn)) == 0
                assert await check.scalar(select(func.count()).select_from(ChattingHistory)) == 0
            # Committing the durable claim hands the wait its answer.
            async with db_session_factory() as recovery:
                assert await s.finish_call_session_bind(
                    recovery, claim=claim, identity=identity, now=NOW,
                )
                await recovery.commit()
            response = await asyncio.wait_for(pending, 5)
            assert response.status_code == 200, (response.status_code, response.text[:400])
        after = await intent_snapshot(db_session_factory, call.id)
        assert after["session_request"] == before["session_request"]
        assert after["session_idempotency_key"] == before["session_idempotency_key"]
        assert after["session_attempt_count"] == before["session_attempt_count"]
        assert worker._observer_count == 0 and worker.observations == {}
        assert "observer_capacity_full" not in [e.reason for e in worker.observer_events]
    finally:
        settings.cache_clear()


async def test_pending_pair_wait_returns_state_while_another_observer_waits(
    db, db_session_factory, monkeypatch,
):
    f, identity, call = await seed(db)
    await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=NOW)
    await db.commit()
    before = await intent_snapshot(db_session_factory, call.id)
    worker = observer_worker(monkeypatch, db_session_factory)
    async with worker.observe("other-call"):
        pending = asyncio.create_task(w.wait_for_pair(
            db_session_factory, member_id=identity.member_id,
            character_id=identity.character_id, timeout_seconds=30,
        ))
        # The old cap of one rejected this waiter; now it holds its own observation.
        assert await wait_for_observers(worker, 2)
        assert await intent_snapshot(db_session_factory, call.id) == before
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert worker._observer_count == 1
    # A normal elapsed observation remains an unfinished result, not a cap error.
    assert not await w.wait_for_pair(
        db_session_factory, member_id=identity.member_id,
        character_id=identity.character_id, timeout_seconds=0.01,
    )
    assert worker._observer_count == 0 and worker.observations == {}
    assert "observer_capacity_full" not in [e.reason for e in worker.observer_events]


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
    # Removing the cap leaves no rejection event behind: cancellation is the only
    # way an observation ends without completing.
    assert [event.reason for event in worker.observer_events] == ["observer_cancelled"]
    event = worker.observer_events[-1]
    assert event.purpose == "session"
    assert event.outcome == "cancelled"
    assert event.active == 0
    assert event.reason == "observer_cancelled"


@pytest.mark.parametrize("winner", ["session_bound", "session_closed", "pair", "end"])
async def test_final_read_preserves_committed_winner_while_another_observer_waits(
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
        # The durable winner arrives after the waiter's first read, while another
        # observer already holds a slot. Admission no longer depends on that slot.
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
                # The committed end wins the race; the answer is its 409, not a
                # capacity rejection of this observer.
                with pytest.raises(DomainError) as error:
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
        # Only the outer observer is still held; the waiter released its own.
        assert worker._observer_count == 1
    assert worker._observer_count == 0 and worker.observations == {}
    # The waiter was admitted next to the outer observer instead of being turned
    # away, so two observations ran to their own conclusion.
    assert len(worker.observer_events) == 2
    assert "observer_capacity_full" not in [e.reason for e in worker.observer_events]
