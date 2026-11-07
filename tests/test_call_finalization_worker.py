import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from app.errors import DomainError
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.services.character import chat_svc
from tests.services.test_call_finalization import seed
from tests.chat_clients import make_chat

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("slow_phase", ["persist", "defer"])
async def test_sweep_deadline_drains_current_db_work_before_lease_recovery(db_session_factory, monkeypatch, slow_phase):
    from sqlalchemy.ext.asyncio import AsyncSession
    from app.config import get_settings
    from app.models.chatting.chat_stream_turn import ChatStreamTurn
    from app.services.chat_stream import reconcile_schedule as schedule, retrieval
    from tests.test_chat_stream_reconcile_schedule import bind_run, ready

    turn_id, _ = await bind_run(db_session_factory)
    settings = get_settings()
    # 결함 창은 비율이 본질이다(느린 flush 0.7s > 실행 예산 0.3s). 느린 러너에서 `db.get` 만으로 예산을
    # 넘겨 느린 flush 에 들어가기 전에 잘리면 `entered` 가 서지 않는다(2026-09-17 CI) — 5배로 넓혔다.
    monkeypatch.setattr(settings, "call_finalization_db_timeout_seconds", 1.0)
    monkeypatch.setattr(settings, "db_cleanup_timeout_seconds", 0.1)
    monkeypatch.setattr(schedule, "execution_seconds", lambda: 0.3)
    monkeypatch.setattr(schedule, "SWEEP_SCHEDULING_MARGIN_SECONDS", 0.1)
    entered, finished = asyncio.Event(), asyncio.Event()
    after_cancel = []
    original_flush = AsyncSession.flush
    original_persist, original_defer = retrieval.persist_terminal_attempt, schedule.defer

    async def slow_flush(db, *args, **kwargs):
        if db.info.get("delay_reconcile"):
            entered.set()
            try:
                await asyncio.sleep(0.7)
                return await original_flush(db, *args, **kwargs)
            finally:
                finished.set()
        return await original_flush(db, *args, **kwargs)

    async def slow_operation(factory, *args, **kwargs):
        async with factory() as db:
            db.info["delay_reconcile"] = True
            await db.get(ChatStreamTurn, turn_id)
            await db.flush()
            after_cancel.append("unexpected work after cancelled DB drain")

    async def lookup(chat, mid, rid, client_id):
        return ready(client_id) if slow_phase == "persist" else (404, None)

    monkeypatch.setattr(AsyncSession, "flush", slow_flush)
    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    monkeypatch.setattr(retrieval if slow_phase == "persist" else schedule,
                        "persist_terminal_attempt" if slow_phase == "persist" else "defer", slow_operation)
    old = asyncio.create_task(retrieval.reconcile_turns_detailed(make_chat(), db_session_factory, turn_ids=[turn_id], strict=False))
    await asyncio.wait_for(entered.wait(), 5)
    filters = schedule.conditions(turn_ids=[turn_id])
    assert not await schedule.claim(db_session_factory, filters, targeted=True)
    result = await asyncio.wait_for(old, 5)
    assert finished.is_set() and not after_cancel and result.unfinished
    assert not await schedule.claim(db_session_factory, filters, targeted=True)
    monkeypatch.setattr(retrieval, "persist_terminal_attempt", original_persist)
    monkeypatch.setattr(schedule, "defer", original_defer)

    async def completed(chat, mid, rid, client_id):
        return ready(client_id)
    monkeypatch.setattr(chat_svc, "generation_result", completed)
    assert result.next_due is None
    # The 300 ms fault window above proves cancellation and lease exclusion.
    # Healthy recovery needs a separate finite budget, not that injected deadline.
    monkeypatch.setattr(schedule, "execution_seconds", lambda: 1.0)
    # What this pins is an order, not a duration: the cancelled owner's cleanup
    # already finished above, so the lease is the only thing left to expire.
    # Waiting for that expiry by polling keeps a loaded machine from turning the
    # order into a failure, which is what a single margin sleep used to do.
    async with db_session_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.reconcile_lease_until is not None
    async with asyncio.timeout(10):
        while (
            await retrieval.reconcile_turns_detailed(make_chat(), db_session_factory, turn_ids=[turn_id])
        ).unfinished:
            await asyncio.sleep(0.02)


async def test_closed_reconciliation_fences_new_admission_and_late_binding(db_session_factory):
    from app.models.chatting.chatting_room import ChattingRoom
    from app.models.chatting.chat_stream_turn import ChatStreamTurn
    from app.services.chat_stream.ledger import ChatStreamLedger

    async with db_session_factory() as db:
        f, identity, _ = await seed(db)
        room_id = await db.scalar(select(ChattingRoom.id))
        pending = await ChatStreamLedger.admit(db, member_id=identity.member_id,
            character_id=identity.character_id, chatting_room_id=room_id,
            client_message_id="paused-before-bind", user_message="pending")
        turn_id = pending.turn.id
        await f.request_run(db, run_id=identity.run_id)
        claim = await f.claim_due(db, now=datetime.now(timezone.utc), lease_seconds=90)
        await db.commit()
    async with db_session_factory() as db:
        assert await f.begin_closed_reconciliation(db, claim=claim, now=datetime.now(timezone.utc), judged=True)
        await db.commit()
    async with db_session_factory() as db:
        with pytest.raises(DomainError):
            await ChatStreamLedger.admit(db, member_id=identity.member_id,
                character_id=identity.character_id, chatting_room_id=room_id,
                client_message_id="after-close", user_message="pending")
    async with db_session_factory() as db:
        with pytest.raises(DomainError):
            await f.bind_admitted_run(db, turn_id=turn_id, identity=identity)
    async with db_session_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.chat_svc_run_id is None and turn.status == "failed"
        assert turn.failure_code == "CALL_CLOSED_BEFORE_BIND"
        assert await f.ingest_settlement(db, claim=claim,
            remote=chat_svc.Settlement(True, run_id=identity.run_id, stage_uid=identity.stage_uid),
            now=datetime.now(timezone.utc)) == "succeeded"
        await db.commit()


async def test_final_pair_locked_check_refuses_to_complete_with_late_pending(db_session_factory):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    async with db_session_factory() as db:
        f, identity, _ = await seed(db)
        await f.request_run(db, run_id=identity.run_id)
        claim = await f.claim_due(db, now=datetime.now(timezone.utc), lease_seconds=90)
        await db.commit()
    async with db_session_factory() as db:
        assert await f.begin_closed_reconciliation(db, claim=claim, now=datetime.now(timezone.utc), judged=True)
        await db.commit()
    # An old/inconsistent writer cannot make the job complete ahead of its row.
    async with db_session_factory() as db:
        await _missing_turns(db, identity)
        await db.commit()
    async with db_session_factory() as db:
        assert await f.ingest_settlement(db, claim=claim,
            remote=chat_svc.Settlement(True, run_id=identity.run_id, stage_uid=identity.stage_uid),
            now=datetime.now(timezone.utc)) == "deferred"
        await db.commit()
        assert (await db.get(ChatRunFinalization, identity.run_id)).settlement is None


async def test_historical_completed_run_requeues_only_existing_unfinished_references(db_session_factory):
    from app.models.chatting.call_finalization_intent import CallFinalizationIntent
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.models.chatting.video_chatting import VideoChatting
    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=datetime.now(timezone.utc))
        claim = await f.claim_due(db, now=datetime.now(timezone.utc), lease_seconds=90)
        await f.ingest_settlement(db, claim=claim,
            remote=chat_svc.Settlement(True, run_id=identity.run_id, stage_uid=identity.stage_uid),
            now=datetime.now(timezone.utc))
        await db.commit()
        call_id = call.id
    async with db_session_factory() as db:
        assert not await f.request_closed_reference_cleanup(db, run_id=identity.run_id)
        run = await db.get(ChatRunFinalization, identity.run_id)
        settled, completed_at = run.settlement, run.completed_at
        call_completed = (await db.get(CallFinalizationIntent, call_id)).completed_at
        await _missing_turns(db, identity)
        await db.commit()
    async with db_session_factory() as db:
        assert await f.request_closed_reference_cleanup(db, run_id=identity.run_id)
        await db.commit()
        run = await db.get(ChatRunFinalization, identity.run_id)
        assert run.state == "pending" and run.settlement == settled and run.completed_at == completed_at
        assert (await db.get(CallFinalizationIntent, call_id)).completed_at == call_completed
        assert (await db.get(VideoChatting, call_id)).status == "ended"


async def _missing_turns(db, identity, count=1):
    from app.models.chatting.chat_stream_turn import ChatStreamTurn
    from app.models.chatting.chatting_room import ChattingRoom

    room_id = await db.scalar(select(ChattingRoom.id))
    for index in range(count):
        db.add(ChatStreamTurn(member_id=identity.member_id, character_id=identity.character_id,
            chatting_room_id=room_id, client_message_id=f"missing-{index}", user_message="pending",
            chat_svc_run_id=identity.run_id, status="pending"))


async def test_wrong_stage_settlement_cannot_retire_missing_references(db_session_factory, monkeypatch):
    from uuid import uuid4
    from app.models.chatting.chat_stream_turn import ChatStreamTurn
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, _ = await seed(db)
        await _missing_turns(db, identity)
        await f.request_run(db, run_id=identity.run_id, force=True)
        await db.commit()

    async def wrong_stage(*args):
        return chat_svc.Settlement(True, run_id=identity.run_id, stage_uid=uuid4())

    async def unexpected_lookup(*args):
        pytest.fail("an unvalidated settlement must not authorize closed cleanup")

    monkeypatch.setattr(chat_svc, "finalize_run", wrong_stage)
    monkeypatch.setattr(chat_svc, "generation_result", unexpected_lookup)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        assert (await db.scalar(select(ChatStreamTurn))).status == "pending"
        run = await db.get(ChatRunFinalization, identity.run_id)
        assert run.state == "pending" and run.settlement is None
        assert run.last_error_code == "SETTLEMENT_IDENTITY_CONFLICT"


async def test_stale_requested_turn_number_does_not_finalize_and_wait_uses_earliest_due(db_session_factory, monkeypatch):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.models.chatting.chat_stream_turn import ChatStreamTurn
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, _ = await seed(db)
        await _missing_turns(db, identity)
        await f.request_run(db, run_id=identity.run_id, force=False, turn_no=999)
        await db.commit()

    async def missing(*args):
        return 404, None

    async def premature(*args):
        pytest.fail("requested turn number is not authoritative remote exhaustion")

    monkeypatch.setattr(chat_svc, "generation_result", missing)
    monkeypatch.setattr(chat_svc, "finalize_run", premature)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        run = await db.get(ChatRunFinalization, identity.run_id)
        turn = await db.scalar(select(ChatStreamTurn))
        assert run.state == "pending" and run.last_error_code == "GENERATION_PENDING"
        # The remote due is a lower bound next to the local backoff, not a replacement:
        # the run waits at least the 1s GENERATION_PENDING floor and at most that floor
        # past the earliest unfinished reference.
        assert turn.reconcile_available_at <= run.available_at <= turn.reconcile_available_at + timedelta(seconds=1)
        assert run.failure_count == 0
    assert not await w.run_one_due(make_chat(), db_session_factory)


@pytest.mark.parametrize("explicit_end", [False, True])
async def test_finite_settlement_drains_missing_references_before_completion(db_session_factory, monkeypatch, explicit_end):
    from app.models.chatting.call_finalization_intent import CallFinalizationIntent
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.models.chatting.chat_stream_turn import ChatStreamTurn
    from app.models.character.character import Character
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await _missing_turns(db, identity, count=33)
        if explicit_end:
            await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=datetime.now(timezone.utc))
        else:
            await f.request_run(db, run_id=identity.run_id, force=False, turn_no=1)
        character_uid = (await db.get(Character, identity.character_id)).character_uid
        await db.commit()
        call_id = call.id

    async def exhausted(*args, **kwargs):
        return {"runId": identity.run_id, "characterUid": str(character_uid), "chapterUid": str(identity.stage_uid),
                "chapter": {"status": "ACTIVE", "turnLimit": 10}, "turn": {"used": 10, "remaining": 0}}

    async def finalize(*args):
        return chat_svc.Settlement(True, run_id=identity.run_id, stage_uid=identity.stage_uid)

    async def missing(*args):
        return 404, None

    monkeypatch.setattr(chat_svc, "_run_body", exhausted)
    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    monkeypatch.setattr(chat_svc, "generation_result", missing)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        run = await db.get(ChatRunFinalization, identity.run_id)
        assert run.state == "pending" and run.settlement is None
        assert (await db.get(CallFinalizationIntent, call_id)).completed_at is None
        assert len(list(await db.scalars(select(ChatStreamTurn).where(ChatStreamTurn.status == "failed")))) == 32
        # A retry now keeps the 1s local backoff floor even when the remaining
        # reference is already overdue. Model the floor having elapsed.
        run = await db.get(ChatRunFinalization, identity.run_id)
        run.available_at = run.available_at - timedelta(seconds=2)
        await db.commit()
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        assert (await db.get(ChatRunFinalization, identity.run_id)).state == "succeeded"
        assert not list(await db.scalars(select(ChatStreamTurn).where(ChatStreamTurn.status == "pending")))
        assert bool((await db.get(CallFinalizationIntent, call_id)).completed_at) is explicit_end


@pytest_asyncio.fixture(autouse=True)
async def remote_run_reads(db_session_factory, monkeypatch):
    from tests.finalization_helpers import stub_registered_run_reads
    stub_registered_run_reads(monkeypatch, db_session_factory)


@pytest_asyncio.fixture
async def db_session_factory(tmp_path):
    # Polling and the worker need independent connections/transactions.
    from app.db.base import Base

    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'worker.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def test_worker_recovers_committed_request_without_wake(
    db_session_factory, monkeypatch
):
    from app.models.chatting.call_finalization_intent import CallFinalizationIntent
    from app.services.conversation.finalization_worker import FinalizationWorker

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_call_end(
            db,
            member_id=identity.member_id,
            call_id=call.id,
            now=datetime.now(timezone.utc),
        )
        await db.commit()
        call_id = call.id

    async def finalize(chat, mid, rid):
        return chat_svc.Settlement(
            True,
            reason_codes=("PASS_REASON",),
            run_id=rid,
            stage_uid=identity.stage_uid,
        )

    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    worker = FinalizationWorker(db_session_factory, make_chat(), poll_seconds=0.01)
    worker.start()
    try:
        async with asyncio.timeout(3):
            while True:
                async with db_session_factory() as db:
                    intent = await db.get(CallFinalizationIntent, call_id)
                    if intent.completed_at:
                        break
                await asyncio.sleep(0.02)
    finally:
        await worker.stop()


async def test_worker_starts_and_drains_fixed_completion_consumers(
    db_session_factory, monkeypatch
):
    from app.config import get_settings
    from app.services.conversation import finalization_lifecycle as lifecycle
    from app.services.conversation import finalization_worker as worker_module
    from app.services.conversation import run_event_consumer, event_driven_recovery

    monkeypatch.setattr(get_settings(), "call_finalization_concurrency", 4)
    expected = {"ordinary": 4, "completion": 4, "observer": 1,
                "event": 1, "recovery": 1, "event_ack": 1, "completion_ack": 1}
    started = dict.fromkeys(expected, 0)
    stopped = dict.fromkeys(expected, 0)
    all_started = asyncio.Event()

    async def block(kind):
        started[kind] += 1
        if started == expected:
            all_started.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped[kind] += 1

    def fixed_loop(kind):
        async def consume(chat, _factory, *, poll_seconds):
            assert _factory is db_session_factory and poll_seconds == 0.01
            await block(kind)
        return consume

    runner = worker_module.FinalizationWorker(db_session_factory, make_chat(), poll_seconds=0.01)
    monkeypatch.setattr(runner, "_consume", lambda: block("ordinary"))
    monkeypatch.setattr(runner, "_observe_changes", lambda: block("observer"))
    monkeypatch.setattr(lifecycle, "consume_completions", fixed_loop("completion"))
    monkeypatch.setattr(lifecycle, "consume_completion_acks", fixed_loop("completion_ack"), raising=False)
    monkeypatch.setattr(run_event_consumer, "consume_events", fixed_loop("event"))
    monkeypatch.setattr(run_event_consumer, "consume_event_acks", fixed_loop("event_ack"), raising=False)
    monkeypatch.setattr(event_driven_recovery, "consume_recovery", fixed_loop("recovery"))
    runner.start()
    runner.start()
    try:
        await asyncio.wait_for(all_started.wait(), 1)
        assert started == expected
    finally:
        await runner.stop()

    assert stopped == started
    assert runner._task is None
    assert worker_module._worker_for(db_session_factory) is None


async def test_remote_success_local_commit_failure_stays_retryable(
    db_session_factory, monkeypatch
):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_run(db, run_id=identity.run_id, force=True)
        await db.commit()
    calls = []

    async def finalize(chat, mid, rid):
        calls.append(rid)
        return chat_svc.Settlement(True, run_id=rid, stage_uid=identity.stage_uid)

    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    real = f.ingest_settlement

    async def broken(*args, **kwargs):
        await real(*args, **kwargs)
        raise RuntimeError("injected precommit failure")

    monkeypatch.setattr(f, "ingest_settlement", broken)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.state == "pending" and row.settlement is None
        row.available_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        await db.commit()
    monkeypatch.setattr(f, "ingest_settlement", real)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        assert (await db.get(ChatRunFinalization, identity.run_id)).state == "succeeded"
    assert calls == ["run-A", "run-A"]


async def test_malformed_200_never_fabricates_fail(monkeypatch):
    async def raw(*args):
        return {
            "runId": "run-A",
            "chapter": {"chapterUid": "11111111-1111-4111-8111-111111111111"},
            "settlement": {"outcome": "PENDING"},
        }

    monkeypatch.setattr(chat_svc, "_finalize_raw", raw)
    assert await chat_svc.finalize_run(make_chat(), 1, "run-A") is None


async def test_worker_survives_iteration_failure(monkeypatch):
    from app.services.conversation import finalization_worker as w

    done = asyncio.Event()
    calls = 0

    async def iteration(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary DB blip")
        done.set()
        return False

    monkeypatch.setattr(w, "run_one_due", iteration)
    worker = w.FinalizationWorker(None, make_chat(), poll_seconds=0.01)
    worker.start()
    try:
        await asyncio.wait_for(done.wait(), 1)
    finally:
        await worker.stop()
    assert calls >= 2


async def test_remote_identity_rejects_wrong_character_and_recovers_without_axes(
    db_session_factory, monkeypatch
):
    from app.models import Character

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        character = await db.get(Character, identity.character_id)
        character_uid = str(character.character_uid)
        await db.commit()
    body = {
        "runId": identity.run_id,
        "chapterUid": str(identity.stage_uid),
        "characterUid": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
    }

    async def read(*args, **kwargs):
        return body

    monkeypatch.setattr(chat_svc, "_run_body", read)
    monkeypatch.setattr("app.db.session.AsyncSessionLocal", db_session_factory)
    assert (
        await chat_svc.resolve_run_identity(
            make_chat(),
            identity.member_id, identity.character_id, identity.run_id
        )
        is None
    )
    body["characterUid"] = character_uid
    initial = await chat_svc.resolve_run_identity(
        make_chat(),
        identity.member_id, identity.character_id, identity.run_id
    )
    recovered = await chat_svc.resolve_run_identity(
        make_chat(),
        identity.member_id, identity.character_id, identity.run_id
    )
    # RunIdentity no longer carries a baseline; recovery must preserve its identity fields.
    assert initial == recovered
    assert initial.stage_uid == identity.stage_uid


async def test_process_stop_after_cancelled_waiter_recovers_by_expired_lease(
    tmp_path, monkeypatch
):
    from sqlalchemy import func
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.db.base import Base
    from app.models import (
        CallFinalizationIntent,
        ChatRunFinalization,
        MemberStageSettlement,
        VideoChatting,
    )
    from app.config import get_settings
    from app.services.conversation import finalization_worker as w

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'cancel.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    from tests.finalization_helpers import stub_registered_run_reads
    stub_registered_run_reads(monkeypatch, factory)
    async with factory() as db:
        f, identity, call = await seed(db)
        await f.request_call_end(
            db,
            member_id=identity.member_id,
            call_id=call.id,
            now=datetime.now(timezone.utc),
        )
        await db.commit()
        call_id = call.id
    started = asyncio.Event()

    async def suspended(*args):
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(chat_svc, "finalize_run", suspended)
    w.lifecycle_events.clear()
    runner = w.FinalizationWorker(factory, make_chat(), poll_seconds=0.01)
    runner.start()
    waiting = asyncio.create_task(
        w.wait_for_call_end(
            factory, member_id=identity.member_id, call_id=call_id, timeout_seconds=60
        )
    )
    await asyncio.wait_for(started.wait(), 2)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    await runner.stop()  # Process loss, independently of HTTP cancellation.
    assert engine.pool.checkedout() == 0, "stopped runner left a checked-out connection"
    cancelled_event = next(
        event for event in w.lifecycle_events if event.outcome == "cancelled"
    )
    assert cancelled_event.purpose == "end"
    # Dispatch is bounded by the fixed consumer count, so the recorded occupancy
    # cannot exceed it and nothing ever waits in front of it.
    concurrency = get_settings().call_finalization_concurrency
    assert cancelled_event.active <= concurrency
    assert cancelled_event.waiting == 0
    assert w.dispatch_in_flight.active == 0
    assert w.dispatch_in_flight.waiting == 0
    assert cancelled_event.reason == "lifecycle_execution_cancelled"
    # Match the real lifespan's process-stop boundary: close its pool as well.
    await engine.dispose()
    async with factory() as db:
        intent = await db.get(CallFinalizationIntent, call_id)
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert intent.end_requested_at is not None and intent.completed_at is None
        assert job.state == "running"
        job.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        await db.commit()

    async def complete(chat, mid, rid):
        return chat_svc.Settlement(True, run_id=rid, stage_uid=identity.stage_uid)

    monkeypatch.setattr(chat_svc, "finalize_run", complete)
    assert await w.run_one_due(make_chat(), factory)
    async with factory() as db:
        assert (await db.get(VideoChatting, call_id)).status == "ended"
        assert (await db.get(CallFinalizationIntent, call_id)).completed_at is not None
        assert (
            await db.scalar(select(func.count()).select_from(MemberStageSettlement))
            == 1
        )
    await engine.dispose()


async def test_late_binding_after_abandon_enqueues_pinned_cleanup(
    db_session_factory, monkeypatch
):
    from app.models import CallFinalizationIntent, ChatRunFinalization
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        intent = await db.get(CallFinalizationIntent, call.id)
        intent.run_id = None
        call.status = "ended"
        call.ended_at = datetime.now(timezone.utc)
        await db.commit()
        await f.bind_call_run(db, call_id=call.id, identity=identity)
        await db.commit()
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "pending" and job.close_without_settlement
    closed = []

    async def read(*args, **kwargs):
        return await snapshot(
            db_session_factory, identity, status="ABANDONED" if closed else "ACTIVE"
        )

    async def close(chat, mid, rid):
        closed.append(rid)
        return True

    monkeypatch.setattr(chat_svc, "_run_body", read)
    monkeypatch.setattr(chat_svc, "close_run_on_exit", close)
    assert await w.run_one_due(make_chat(), db_session_factory)
    assert closed == ["run-A"]
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "idle" and job.settlement is None
        await f.request_run(db, run_id=identity.run_id, turn_no=10)
        assert job.state == "idle"


async def test_forced_reset_observing_abandon_does_not_retry_judgment_forever(
    db_session_factory, monkeypatch
):
    from app.models import ChatRunFinalization
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_run(db, run_id=identity.run_id, force=True)
        call.status = "ended"
        call.ended_at = datetime.now(timezone.utc)
        await db.commit()

    async def finalize(*args):
        return None

    async def read(*args, **kwargs):
        return await snapshot(db_session_factory, identity, status="ABANDONED")

    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    monkeypatch.setattr(chat_svc, "_run_body", read)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "idle" and job.settlement is None


def _stale_active_control(run_id):
    """drain 때 찍힌 뒤 더 오지 않는 RUN_STATE — dev 2026-10-26 run_0baef… 의 모양."""
    from app.models.chatting.chat_run_control_projection import ChatRunControlProjection

    return ChatRunControlProjection(
        run_id=run_id, state_version=0, state_digest="d" * 64, admission_closed=False,
        status="ACTIVE", turn_limit=10, used_turns=0, assessed_through_turn=0,
        cutoff_turn=None, content_ref="release-1", applied_through_turn=1,
    )


async def test_confirmed_abandon_is_not_held_by_a_stale_active_projection(
    db_session_factory, monkeypatch
):
    """REST 가 ABANDONED 를 확인했는데 이벤트가 끊겨 Control 이 ACTIVE 에 멈춘 run 은 예전엔
    GENERATION_PENDING 으로 영원히 미뤄져, 같은 쌍의 새 통화가 60초 대기 뒤 503 이었다."""
    from app.models import ChatRunFinalization
    from app.models.chatting.chat_run_control_projection import ChatRunControlProjection
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        db.add(_stale_active_control(identity.run_id))
        await f.request_run(db, run_id=identity.run_id, force=True)
        call.status = "ended"
        call.ended_at = datetime.now(timezone.utc)
        await db.commit()

    async def finalize(*args):
        return None

    async def read(*args, **kwargs):
        return await snapshot(db_session_factory, identity, status="ABANDONED")

    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    monkeypatch.setattr(chat_svc, "_run_body", read)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "idle" and job.last_error_code != "GENERATION_PENDING"
        control = await db.get(ChatRunControlProjection, identity.run_id)
        assert (control.status, control.admission_closed, control.used_turns) == ("ABANDONED", True, 1)


async def test_receipts_enabled_still_settles_a_run_that_was_never_projected(
    db_session_factory, monkeypatch
):
    """수신을 켜도, 수신이 꺼진 동안 만들어져 투영이 없는 run 의 확인된 종료는 옛 경로로 끝난다.
    예전엔 `control_missing` 으로 영원히 미뤄졌다."""
    from app.config import get_settings
    from app.models import ChatRunFinalization
    from app.services.conversation import finalization_worker as w

    monkeypatch.setattr(get_settings(), "chat_run_events_enabled", True)
    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_run(db, run_id=identity.run_id, force=True)
        call.status = "ended"
        call.ended_at = datetime.now(timezone.utc)
        await db.commit()

    async def finalize(*args):
        return None

    async def read(*args, **kwargs):
        return await snapshot(db_session_factory, identity, status="ABANDONED")

    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    monkeypatch.setattr(chat_svc, "_run_body", read)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "idle" and job.last_error_code != "GENERATION_PENDING"
        # 확인된 종료가 없는 경로(깨우기)는 여전히 투영을 요구한다.
        assert await f._unfinished_reference_due(db, identity.run_id) is not None


async def test_settlement_is_not_held_by_a_stale_active_projection(db_session_factory):
    """정산은 chapter COMPLETED 에서만 만들어진다 — 그 자체로 종료 확인이라 낡은 ACTIVE 가 막지 않는다."""
    from app.models.chatting.chat_run_control_projection import ChatRunControlProjection

    async with db_session_factory() as db:
        f, identity, _ = await seed(db)
        db.add(_stale_active_control(identity.run_id))
        await f.request_run(db, run_id=identity.run_id)
        claim = await f.claim_due(db, now=datetime.now(timezone.utc), lease_seconds=90)
        await db.commit()
    async with db_session_factory() as db:
        assert await f.begin_closed_reconciliation(db, claim=claim, now=datetime.now(timezone.utc), judged=True)
        await db.commit()
    async with db_session_factory() as db:
        assert await f.ingest_settlement(db, claim=claim,
            remote=chat_svc.Settlement(True, run_id=identity.run_id, stage_uid=identity.stage_uid),
            now=datetime.now(timezone.utc)) == "succeeded"
        await db.commit()
        assert (await db.get(ChatRunControlProjection, identity.run_id)).status == "COMPLETED"


async def test_automatic_malformed_run_snapshot_never_forces_finalize(
    db_session_factory, monkeypatch
):
    from app.models import ChatRunFinalization
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_run(db, run_id=identity.run_id, turn_no=1)
        await db.commit()
    finalized = []

    async def read(*args, **kwargs):
        return {}

    async def finalize(*args):
        finalized.append(args)
        return None

    monkeypatch.setattr(chat_svc, "_run_body", read)
    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    assert await w.run_one_due(make_chat(), db_session_factory)
    assert finalized == []
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "pending" and job.last_error_code == "RUN_UNAVAILABLE"


async def snapshot(factory, identity, *, status="ACTIVE", settlement=None):
    from app.models import Character

    async with factory() as db:
        character = await db.get(Character, identity.character_id)
        uid = str(character.character_uid)
    return {
        "runId": identity.run_id,
        "chapterUid": str(identity.stage_uid),
        "characterUid": uid,
        "chapter": {"status": status, "turnLimit": 10},
        "turn": {"used": 1, "remaining": 9},
        "relationship": {"axes": {"trust": 10}},
        "settlement": settlement,
    }


async def test_cleanup_ingests_judgment_that_wins_remote_close_race(
    db_session_factory, monkeypatch
):
    from sqlalchemy import func

    from app.models import (
        CallFinalizationIntent,
        ChatRunFinalization,
        MemberStageSettlement,
    )
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        (await db.get(CallFinalizationIntent, call.id)).run_id = None
        call.status = "ended"
        await db.commit()
        await f.bind_call_run(db, call_id=call.id, identity=identity)
        await db.commit()
    reads = 0

    async def read(*args, **kwargs):
        nonlocal reads
        reads += 1
        return await snapshot(
            db_session_factory,
            identity,
            status="ACTIVE" if reads == 1 else "COMPLETED",
            settlement=None
            if reads == 1
            else {"outcome": "PASS", "reasonCodes": ["GOOD"]},
        )

    async def close(*args):
        return True

    monkeypatch.setattr(chat_svc, "_run_body", read)
    monkeypatch.setattr(chat_svc, "close_run_on_exit", close)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "succeeded" and job.settlement["passed"]
        assert (
            await db.scalar(select(func.count()).select_from(MemberStageSettlement))
            == 1
        )


async def test_automatic_completed_free_chat_retires_without_judgment(
    db_session_factory, monkeypatch
):
    from app.models import ChatRunFinalization
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_run(db, run_id=identity.run_id, turn_no=1)
        await db.commit()

    async def read(*args, **kwargs):
        body = await snapshot(db_session_factory, identity, status="COMPLETED")
        body["chapter"]["turnLimit"] = None
        body["turn"]["remaining"] = None
        return body

    calls = []

    async def finalize(*args):
        calls.append(args)
        return None

    monkeypatch.setattr(chat_svc, "_run_body", read)
    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    assert await w.run_one_due(make_chat(), db_session_factory)
    assert calls == []
    async with db_session_factory() as db:
        assert (await db.get(ChatRunFinalization, identity.run_id)).state == "idle"


async def test_cleanup_completed_gated_run_requires_valid_judgment(
    db_session_factory, monkeypatch
):
    from app.models import CallFinalizationIntent, ChatRunFinalization
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        (await db.get(CallFinalizationIntent, call.id)).run_id = None
        call.status = "ended"
        await db.commit()
        await f.bind_call_run(db, call_id=call.id, identity=identity)
        await db.commit()

    async def read(*args, **kwargs):
        return await snapshot(db_session_factory, identity, status="COMPLETED")

    async def close(*args):
        return True

    monkeypatch.setattr(chat_svc, "_run_body", read)
    monkeypatch.setattr(chat_svc, "close_run_on_exit", close)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "pending" and job.settlement is None


@pytest.mark.parametrize("exit_kind", ["abandon", "free_reset"])
async def test_bound_exit_recovers_after_request_loss_before_remote_close(
    db_session_factory, monkeypatch, exit_kind
):
    from app.models import (
        Character,
        CharacterStage,
        ChatRunFinalization,
        ChattingHistory,
        ChattingRoom,
    )
    from app.services.conversation import finalization_worker as w
    from app.services.conversation import service

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        (await db.get(Character, identity.character_id)).chat_enabled = True
        if exit_kind == "free_reset":
            chapter = await db.scalar(
                select(CharacterStage).where(
                    CharacterStage.stage_uid == identity.stage_uid
                )
            )
            chapter.turn_limit = None
            chapter.mode = "FREE_CHAT"
            room = await db.scalar(select(ChattingRoom))
            db.add(
                ChattingHistory(
                    chatting_room_id=room.id,
                    sender_type="user",
                    message_type="text",
                    content="hello",
                    created_at=call.started_at,
                    occurred_at=call.started_at,
                )
            )
        await db.commit()
        original_wait = w.wait_for_pair

        async def request_lost(*args, **kwargs):
            raise asyncio.CancelledError()

        monkeypatch.setattr(w, "wait_for_pair", request_lost)
        monkeypatch.setattr(chat_svc, "close_run_on_exit", request_lost)
        if exit_kind == "free_reset":
            # 이어하기(ADR-0024) 이후 재진입은 살아 있는 run 을 접지 않는다. 정리 요청이
            # 고정되는 재진입은 chat-svc 가 이미 run 을 닫은 경우다.
            async def closed_remotely(chat, member_id, run_id):
                return chat_svc.liveness_of(
                    {"chapter": {"status": "COMPLETED", "turnLimit": None}, "turn": {"used": 1, "remaining": None}}
                )

            monkeypatch.setattr(chat_svc, "run_liveness", closed_remotely)
        try:
            if exit_kind == "abandon":
                await service.abandon_call(
                    db, member_id=identity.member_id, call_id=call.id
                )
            else:
                await service.start_call(
                    make_chat(),
                    db, member_id=identity.member_id, character_id=identity.character_id
                )
        except asyncio.CancelledError:
            pass
        old_call_id = call.id
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "pending" and job.close_without_settlement
    closed = []

    async def close(chat, mid, rid):
        closed.append(rid)
        return True

    async def read(*args, **kwargs):
        body = await snapshot(
            db_session_factory,
            identity,
            status=("COMPLETED" if exit_kind == "free_reset" else "ABANDONED")
            if closed
            else "ACTIVE",
        )
        if exit_kind == "free_reset":
            body["chapter"]["turnLimit"] = None
            body["turn"]["remaining"] = None
        return body

    monkeypatch.setattr(w, "wait_for_pair", original_wait)
    monkeypatch.setattr(chat_svc, "close_run_on_exit", close)
    monkeypatch.setattr(chat_svc, "_run_body", read)
    assert await w.run_one_due(make_chat(), db_session_factory)
    assert closed == [identity.run_id]
    async with db_session_factory() as db:
        later = await service.start_call(
            make_chat(),
            db, member_id=identity.member_id, character_id=identity.character_id
        )
        assert later.id != old_call_id
        from dataclasses import replace

        await f.bind_call_run(
            db, call_id=later.id, identity=replace(identity, run_id="run-B")
        )
        assert (await db.get(ChatRunFinalization, identity.run_id)).state == "idle"


@pytest.mark.parametrize(
    "remote_status,turn_limit", [("ABANDONED", 10)]
)
async def test_unjudged_remote_terminal_cannot_complete_accepted_explicit_end(
    db_session_factory, monkeypatch, remote_status, turn_limit
):
    from app.models import CallFinalizationIntent, ChatRunFinalization, VideoChatting
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_call_end(
            db,
            member_id=identity.member_id,
            call_id=call.id,
            now=datetime.now(timezone.utc),
        )
        call_id = call.id
        await db.commit()

    async def finalize(*args):
        return None

    async def read(*args, **kwargs):
        body = await snapshot(db_session_factory, identity, status=remote_status)
        body["chapter"]["turnLimit"] = turn_limit
        body["turn"]["remaining"] = None if turn_limit is None else 9
        return body

    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    monkeypatch.setattr(chat_svc, "_run_body", read)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        intent = await db.get(CallFinalizationIntent, call_id)
        assert (
            job.state == "pending"
            and job.settlement is None
            and not job.close_without_settlement
        )
        assert intent.end_requested_at is not None and intent.completed_at is None
        assert (await db.get(VideoChatting, call_id)).status == "active"


async def test_lifecycle_metrics_record_due_age_claim_wait_and_execution_without_ids(
    db_session_factory, monkeypatch
):
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_call_end(
            db, member_id=identity.member_id, call_id=call.id, now=w.now()
        )
        await db.commit()

    async def finalized(chat, member_id, run_id):  # noqa: ARG001
        return chat_svc.Settlement(
            True, run_id=run_id, stage_uid=identity.stage_uid
        )

    w.lifecycle_events.clear()
    monkeypatch.setattr(chat_svc, "finalize_run", finalized)

    assert await w.run_one_due(make_chat(), db_session_factory)

    event = w.lifecycle_events[-1]
    assert event.purpose == "end"
    assert event.due_age_ms >= 0
    assert event.claim_wait_ms >= 0
    assert event.execution_ms >= 0
    assert event.outcome == "succeeded"
    assert event.active == 0
    assert set(event.__dataclass_fields__) == {
        "purpose",
        "active",
        "waiting",
        "due_age_ms",
        "claim_wait_ms",
        "execution_ms",
        "outcome",
        "reason",
    }


# Background consumers and request waiters must have independent transactions.
# A shared in-memory SQLite connection lets a reader rollback the runner claim.
@pytest.mark.independent_transactions
async def test_same_run_waiters_do_not_execute_or_cancel_runner(db_session_factory, monkeypatch):
    from app.services.conversation import finalization_worker as w
    from app.models import CallFinalizationIntent

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=w.now())
        await db.commit()
        call_id = call.id
    entered = asyncio.Event()
    release = asyncio.Event()
    calls = 0
    cancelled = False
    async def finalize(chat, mid, rid):
        nonlocal calls, cancelled
        calls += 1
        entered.set()
        try:
            await release.wait()
            return chat_svc.Settlement(True, run_id=rid, stage_uid=identity.stage_uid)
        except asyncio.CancelledError:
            cancelled = True
            raise
    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    runner = w.FinalizationWorker(db_session_factory, make_chat(), poll_seconds=0.01)
    runner.start()
    # 시한은 상한일 뿐이다 — 보통 0.1초 안에 끝난다. 바쁜 CI 러너에서 1초로는 정산 시작을
    # 못 보고 TimeoutError 로 떨어진 적이 있다(2026-10-28 api-svc #212). 대기자 시한도 같이
    # 늘려, 정산이 늦게 시작해도 풀어 주기 전에 대기자가 먼저 끝나지 않게 한다.
    waiters = [asyncio.create_task(w.wait_for_call_end(db_session_factory,
        member_id=identity.member_id, call_id=call_id, timeout_seconds=15)) for _ in range(8)]
    waiters.append(asyncio.create_task(w.wait_for_pair(db_session_factory,
        member_id=identity.member_id, character_id=identity.character_id, timeout_seconds=15)))
    try:
        await asyncio.wait_for(entered.wait(), 10)
        await asyncio.sleep(0.05)
        assert len(runner.observations) == 1
        waiters[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiters[0]
        assert not cancelled
        release.set()
        states = await asyncio.gather(*waiters[1:])
        assert all(s.completed for s in states[:-1]) and states[-1] is True
        assert calls == 1
        assert not runner.observations
        async with db_session_factory() as db:
            assert (await db.get(CallFinalizationIntent, call_id)).completed_at is not None
    finally:
        release.set()
        for task in waiters:
            if not task.done():
                task.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)
        await runner.stop()
    assert runner._task is None


async def test_waiter_without_lifespan_never_starts_ephemeral_execution(db_session_factory, monkeypatch):
    from app.services.conversation import finalization_worker as w
    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=w.now())
        await db.commit()
        call_id = call.id
    async def forbidden(*args, **kwargs):
        pytest.fail("HTTP waiter claimed durable work")
    monkeypatch.setattr(w, "run_one_due", forbidden)
    state = await w.wait_for_call_end(db_session_factory, member_id=identity.member_id,
                                     call_id=call_id, timeout_seconds=0.1)
    assert not state.completed


async def test_mixed_runs_and_http_waiters_share_fixed_execution_max(db_session_factory, monkeypatch):
    from dataclasses import replace
    from app.config import get_settings
    from app.services.conversation import finalization_worker as w

    monkeypatch.setattr(get_settings(), "call_finalization_concurrency", 2)
    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=w.now())
        for i in range(5):
            another = replace(identity, run_id=f"run-extra-{i}")
            await f.register_run(db, identity=another)
            await f.request_run(db, run_id=another.run_id, force=True)
        await db.commit()
        call_id = call.id
    entered = asyncio.Queue()
    release = asyncio.Event()
    active = maximum = 0
    async def finalize(chat, mid, rid):
        nonlocal active, maximum
        active += 1
        maximum = max(active, maximum)
        await entered.put(rid)
        try:
            await release.wait()
            return chat_svc.Settlement(True, run_id=rid, stage_uid=identity.stage_uid)
        finally:
            active -= 1
    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    runner = w.FinalizationWorker(db_session_factory, make_chat(), poll_seconds=0.01)
    runner.start()
    runner.start()  # Repeated start never constructs another pool.
    waiters = [asyncio.create_task(w.wait_for_call_end(db_session_factory,
        member_id=identity.member_id, call_id=call_id, timeout_seconds=15)) for _ in range(3)]
    waiters += [asyncio.create_task(w.wait_for_pair(db_session_factory,
        member_id=identity.member_id, character_id=identity.character_id, timeout_seconds=15)) for _ in range(3)]
    try:
        # 상한일 뿐이다 — 빠른 기계는 바로 지나간다. 1초는 바쁜 CI 에서 모자랐다.
        await asyncio.wait_for(entered.get(), 10)
        await asyncio.wait_for(entered.get(), 10)
        await asyncio.sleep(0.05)
        assert entered.empty() and maximum == 2
        release.set()
        results = await asyncio.gather(*waiters)
        assert all(state.completed for state in results[:3])
        assert all(results[3:])
        assert maximum == 2
    finally:
        release.set()
        for waiter in waiters:
            if not waiter.done():
                waiter.cancel()
        await asyncio.gather(*waiters, return_exceptions=True)
        await runner.stop()
    assert active == 0
    assert w._worker_for(db_session_factory) is None


async def test_attempt_deadline_records_retry_and_releases_slot(db_session_factory, monkeypatch):
    from app.services.conversation import finalization_worker as w
    from app.models import ChatRunFinalization
    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_run(db, run_id=identity.run_id, force=True)
        await db.commit()
    async def never(*args):
        await asyncio.Event().wait()
    monkeypatch.setattr(chat_svc, "finalize_run", never)
    monkeypatch.setattr(w, "attempt_timeout_seconds", lambda settings: 0.01)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        job = await db.get(ChatRunFinalization, identity.run_id)
        assert job.state == "pending" and job.last_error_code == "ATTEMPT_TIMEOUT"
    assert w.dispatch_in_flight.active == 0


async def test_waiter_cancellation_drains_session_close_before_returning(db_session_factory):
    from sqlalchemy.ext.asyncio import AsyncSession
    from app.services.conversation import finalization_worker as w
    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await db.commit()
        call_id = call.id
    closing = asyncio.Event()
    release = asyncio.Event()
    closed = asyncio.Event()
    class SlowClosingSession(AsyncSession):
        async def close(self):
            closing.set()
            await release.wait()
            await super().close()
            closed.set()
    factory = async_sessionmaker(db_session_factory.kw["bind"], class_=SlowClosingSession, expire_on_commit=False)
    waiting = asyncio.create_task(w.wait_for_call_end(factory, member_id=identity.member_id,
        call_id=call_id, timeout_seconds=0.1))
    try:
        await asyncio.wait_for(closing.wait(), 1)
        waiting.cancel()
        await asyncio.sleep(0.01)
        assert not waiting.done(), "cancel returned while DB close task still owned a connection"
    finally:
        release.set()
        await asyncio.gather(waiting, return_exceptions=True)
        await asyncio.wait_for(closed.wait(), 1)
    assert closed.is_set()


async def test_free_chat_explicit_end_recovers_close_loss_and_has_no_settlement(db_session_factory, monkeypatch):
    from sqlalchemy import func
    from app.models import CharacterStage, CallFinalizationIntent, ChatRunFinalization, ChattingHistory, MemberStageSettlement
    from app.services.conversation import finalization_worker as w, service
    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        stage = await db.scalar(select(CharacterStage).where(CharacterStage.stage_uid == identity.stage_uid))
        stage.mode, stage.turn_limit = "FREE_CHAT", None
        await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=w.now())
        await db.commit()
    closes = []
    async def read(*args, **kwargs):
        body = await snapshot(db_session_factory, identity, status="COMPLETED" if closes else "ACTIVE")
        body["chapter"]["turnLimit"] = None
        body["turn"] = {"used": 12, "remaining": None}
        return body
    async def close(chat, mid, rid):
        closes.append(rid)
        return False  # Remote committed, but HTTP response was lost.
    async def forbidden(*args, **kwargs):
        raise AssertionError("FREE_CHAT must never request assessment/finalize")
    monkeypatch.setattr(chat_svc, "_run_body", read)
    monkeypatch.setattr(chat_svc, "close_run_on_exit", close)
    monkeypatch.setattr(chat_svc, "finalize_run", forbidden)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        row.available_at = w.now() - timedelta(seconds=1)
        await db.commit()
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        intent = await db.get(CallFinalizationIntent, call.id)
        assert intent.completed_at is not None
        result = await service.end_call(make_chat(), db, member_id=identity.member_id, call_id=call.id)
        assert result.call.status == "ended" and result.call.mission_cleared is None
        assert await db.scalar(select(func.count()).select_from(MemberStageSettlement)) == 0
        assert await db.scalar(select(func.count()).select_from(ChattingHistory).where(ChattingHistory.message_type == "call_end")) == 1
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.settlement is None and row.state == "succeeded"
    assert closes == [identity.run_id]


@pytest.mark.parametrize("operation_kind", ["message", "opening"])
async def test_confirmed_free_chat_close_retires_never_admitted_turn_without_history(db_session_factory, monkeypatch, operation_kind):
    from app.models import CharacterStage, CallFinalizationIntent, ChatStreamTurn, ChattingRoom
    from app.services.chat_stream.ledger import ChatStreamLedger
    from app.services.conversation import finalization_worker as w
    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        stage = await db.scalar(select(CharacterStage).where(CharacterStage.stage_uid == identity.stage_uid))
        stage.mode, stage.turn_limit = "FREE_CHAT", None
        room = await db.scalar(select(ChattingRoom))
        admitted = await ChatStreamLedger.admit(db, member_id=identity.member_id, character_id=identity.character_id,
            chatting_room_id=room.id, client_message_id="before-dispatch", user_message="hello" if operation_kind == "message" else "",
            operation_kind=operation_kind)
        await f.bind_admitted_run(db, turn_id=admitted.turn.id, identity=identity)
        turn_id = admitted.turn.id
        await f.request_call_end(db, member_id=identity.member_id, call_id=call.id, now=w.now())
        await db.commit()
    async def read(*args, **kwargs):
        body = await snapshot(db_session_factory, identity, status="COMPLETED")
        body["chapter"]["turnLimit"] = None
        body["turn"] = {"used": 0, "remaining": None}
        return body
    async def missing(*args): return 404, None
    monkeypatch.setattr(chat_svc, "_run_body", read)
    monkeypatch.setattr(chat_svc, "generation_result", missing)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        assert (await db.get(CallFinalizationIntent, call.id)).completed_at is not None
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == "failed" and turn.failure_code == "RUN_CLOSED_BEFORE_ACCEPTED"
        assert turn.generation_job_id is None and turn.terminal_event_id is None


async def _due(factory, run_id):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization

    async with factory() as db:
        row = await db.get(ChatRunFinalization, run_id)
        # 하루 전으로 둔다. 시계를 고정한 시험(w.now 를 시작 시각으로 묶음)에서 1초 전으로 두면
        # 느린 CI 에서 시험 진행이 1초를 넘는 순간 고정 시계보다 늦어져 '아직 때가 아님'이 됐다.
        row.available_at = datetime.now(timezone.utc) - timedelta(days=1)
        await db.commit()


async def test_end_waiter_reports_confirmed_missing_run_as_closed(db_session_factory, monkeypatch):
    from app.models import Character, ChatRunFinalization
    from app.services.conversation import service

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        character = await db.get(Character, identity.character_id)
        character.chat_enabled = True
        await f.request_run(db, run_id=identity.run_id, force=True)
        row = await db.get(ChatRunFinalization, identity.run_id)
        first_seen = int(datetime.now(timezone.utc).timestamp()) - 130
        row.last_error_code = f"RUN_GONE_2_{first_seen}"
        await db.commit()
        call_id = call.id

    async def missing(*args, **kwargs):
        return None

    async def gone(*args, **kwargs):
        return True

    monkeypatch.setattr(chat_svc, "finalize_run", missing)
    monkeypatch.setattr(chat_svc, "_run_body", missing)
    monkeypatch.setattr(chat_svc, "run_is_gone", gone)
    async with db_session_factory() as db:
        with pytest.raises(DomainError) as exc:
            async with asyncio.timeout(3):
                await service.end_call(make_chat(), db, member_id=identity.member_id, call_id=call_id)
        assert exc.value.status_code == 409
        assert exc.value.detail["code"] == "CALL_RUN_CLOSED"


@pytest.mark.parametrize("request_kind", ["force", "explicit_end", "cleanup", "check", "check_pending"])
async def test_confirmed_gone_run_retires_unjudged_after_repeated_404(
    db_session_factory, monkeypatch, request_kind
):
    """chat-svc 가 run 을 모른다(404)고 거듭 답하면 판정 없이 은퇴시켜 통화 쌍을 풀어 준다.

    은퇴는 원장 작업의 관점이다 — 행·통화·전사는 그대로 두고 close_without_settlement 로
    닫아 다음 start_call 이 새 통화를 열게 한다. 관계 단계는 건드리지 않는다.
    """
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.services.character import relationship
    from app.services.conversation import finalization_worker as w
    from app.services.conversation import service

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        if request_kind == "explicit_end":
            await f.request_call_end(
                db, member_id=identity.member_id, call_id=call.id,
                now=datetime.now(timezone.utc),
            )
        elif request_kind == "cleanup":
            await f.request_exact_run_cleanup(db, run_id=identity.run_id)
        elif request_kind in ("check", "check_pending"):
            await f.request_run(db, run_id=identity.run_id, turn_no=1)
        else:
            await f.request_run(db, run_id=identity.run_id, force=True)
        await db.commit()
        stage_before = await relationship.get_stage(
            db, member_id=identity.member_id, character_id=identity.character_id
        )

    async def missing(*args, **kwargs):
        return None

    async def gone(chat, member_id, run_id):
        return True

    async def no_result(chat, member_id, run_id):
        return None

    async def generation_pending(*args, **kwargs):
        return False

    monkeypatch.setattr(chat_svc, "_run_body", missing)
    monkeypatch.setattr(chat_svc, "run_is_gone", gone)
    monkeypatch.setattr(chat_svc, "finalize_run", no_result)
    if request_kind == "check_pending":
        monkeypatch.setattr(w, "_completed_turns_available", generation_pending)
    clock = {"now": datetime.now(timezone.utc)}
    monkeypatch.setattr(w, "now", lambda: clock["now"])

    # 1·2회째: 아직 은퇴하지 않는다 — 배포 중 라우팅 오류·복제 지연일 수 있다.
    for expected in (1, 2):
        assert await w.run_one_due(make_chat(), db_session_factory)
        async with db_session_factory() as db:
            row = await db.get(ChatRunFinalization, identity.run_id)
            assert row.state == "pending"
            assert row.close_without_settlement == (request_kind == "cleanup")
            assert row.last_error_code.startswith(f"RUN_GONE_{expected}_")
        await _due(db_session_factory, identity.run_id)

    # 3회째지만 최소 관찰 시간이 안 찼다 — 여전히 재시도.
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.state == "pending" and row.last_error_code.startswith("RUN_GONE_3_")
    await _due(db_session_factory, identity.run_id)

    # 관찰 시간이 찬 뒤의 404 — 은퇴.
    clock["now"] = clock["now"] + timedelta(seconds=f.RUN_GONE_MIN_SECONDS + 1)
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.state == "idle" and row.close_without_settlement
        assert row.last_error_code == "RUN_GONE" and row.settlement is None
        from app.models import CallFinalizationIntent, VideoChatting

        retired_call = await db.get(VideoChatting, call.id)
        intent = await db.get(CallFinalizationIntent, call.id)
        assert retired_call.status == "ended" and retired_call.ended_at is not None
        assert retired_call.mission_cleared is None
        assert intent.run_id == identity.run_id and intent.completed_at is None
        assert (intent.end_requested_at is not None) == (request_kind == "explicit_end")
        with pytest.raises(DomainError) as exc:
            await service.end_call(make_chat(), db, member_id=identity.member_id, call_id=call.id)
        assert exc.value.status_code == 409
        assert exc.value.detail["code"] == "CALL_RUN_CLOSED"
        stage_after = await relationship.get_stage(
            db, member_id=identity.member_id, character_id=identity.character_id
        )
        assert stage_after == stage_before
        # 다음 통화 시작이 지난 판을 접고 새 판을 연다 — 사용자가 풀린다.
        later = await service.start_call(
            make_chat(),
            db, member_id=identity.member_id, character_id=identity.character_id
        )
        assert later.id != call.id
        await db.commit()
    # 은퇴한 작업은 더 이상 due 가 아니다.
    assert not await w.run_one_due(make_chat(), db_session_factory)


@pytest.mark.parametrize("force", [True, False])
async def test_gone_streak_resets_when_run_reappears(db_session_factory, monkeypatch, force):
    """404 뒤에 다시 읽히면 은퇴 카운트는 처음부터다."""
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.services.conversation import finalization_worker as w

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        await f.request_run(db, run_id=identity.run_id, force=force, turn_no=1)
        await db.commit()
    state = {"gone": True}

    async def body(*args, **kwargs):
        if state["gone"]:
            return None
        return await snapshot(db_session_factory, identity)

    async def gone(chat, member_id, run_id):
        return state["gone"]

    async def no_result(chat, member_id, run_id):
        return None

    monkeypatch.setattr(chat_svc, "_run_body", body)
    monkeypatch.setattr(chat_svc, "run_is_gone", gone)
    monkeypatch.setattr(chat_svc, "finalize_run", no_result)
    assert await w.run_one_due(make_chat(), db_session_factory)
    await _due(db_session_factory, identity.run_id)
    state["gone"] = False
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.state == ("pending" if force else "idle")
        assert not row.close_without_settlement
        assert not (row.last_error_code or "").startswith("RUN_GONE")
        # A later 404 starts a fresh observation window, even after an idle check.
        await f.request_run(db, run_id=identity.run_id, turn_no=2)
        await db.commit()
    await _due(db_session_factory, identity.run_id)
    state["gone"] = True
    assert await w.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.state == "pending" and row.last_error_code.startswith("RUN_GONE_1_")
