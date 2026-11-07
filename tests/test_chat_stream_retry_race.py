"""Retry admission keeps its budget while the previous terminal arrives late."""

# ruff: noqa: F811 -- imported pytest fixture is injected by parameter name

import json
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import select

from app.api.routes import conversation_stream
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.persistence import persist_terminal_attempt
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    NormalizedStreamFrame,
)
from app.services.chat_stream.upstream import ManagedUpstream
from tests.test_chat_stream_accepted_recovery import setup
from tests.test_conversation_stream_api import (
    BytesStream,
    _accepted,
    _request,
    _stream_app,
    maker,  # noqa: F401 -- shared pytest fixture
)
from tests.chat_clients import make_chat


def terminal(*, ready=False, retryable=True, attempt=1, event_id=2):
    data = {"turnNo": 1}
    data.update(
        {"segments": [{"segmentId": "s1", "text": "canonical"}]}
        if ready
        else {"errorCode": "CLIENT_DISCONNECTED", "retryable": retryable}
    )
    return NormalizedStreamFrame(
        raw=b"",
        event="output_ready" if ready else "failed",
        event_id=event_id,
        generation_job_id="job-1",
        attempt=attempt,
        data=data,
        terminal=True,
    )


async def persist(factory, turn_id, frame):
    return await persist_terminal_attempt(
        factory,
        turn_id,
        frame,
        occurred_at=datetime(2026, 9, 9, tzinfo=UTC),
        run_id="run-1",
        execution_mode=GenerationExecutionMode.INLINE,
    )


class RetryUpstream:
    def __init__(self, *, operation, retry_frame=None, before_retry=None):
        self.operation = operation
        self.retry_frame = retry_frame or _accepted(attempt=2, event_id=3)
        self.before_retry = before_retry
        self.calls = []

    async def open_message(self, **kwargs):
        self.calls.append(kwargs)
        if len(self.calls) == 1:
            frame = _accepted()
        else:
            if self.before_retry:
                await self.before_retry()
            frame = self.retry_frame
        if self.operation == "opening":
            frame = frame.replace(b'"turnNo":1', b'"turnNo":0')
        return ManagedUpstream(httpx.Response(200, stream=BytesStream([frame])))

    open_opening = open_message


def source_failure(upstream, *, operation="messages", status="failed", retryable=True):
    async def result(chat, member_id, run_id, client_id):
        frame = terminal(retryable=retryable)
        turn_no = 0 if operation == "opening" else 1
        return 200, {
            "runId": run_id,
            "clientMessageId": client_id,
            "userMessage": None if operation == "opening" else "hello",
            "generationJobId": "job-1",
            "turnNo": turn_no,
            "attempt": 1,
            "executionMode": "inline",
            "status": status,
            "terminal": None
            if status == "generating"
            else {
                "eventId": 2,
                "eventType": "failed",
                "occurredAt": "2026-09-09T00:00:00Z",
                "data": {**frame.data, "turnNo": turn_no},
            },
        }

    return result


async def request(app, operation, client_id="retry-race"):
    return await _request(
        app,
        "POST",
        f"/api/v1/conversations/luna/{operation}:stream",
        json={"message": "hello", "client_message_id": client_id}
        if operation == "messages"
        else {},
    )


@pytest.mark.parametrize("operation", ["messages", "opening"])
async def test_immediate_retry_refreshes_finite_failure_before_next_attempt(
    monkeypatch,
    maker,
    operation,
):
    await setup(monkeypatch, maker)

    async def ensure(*args):
        return "run-1"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run", ensure)
    upstream = RetryUpstream(operation=operation)
    monkeypatch.setattr(
        conversation_stream.chat_svc,
        "generation_result",
        source_failure(upstream, operation=operation),
    )
    capacity = StreamCapacity(limit=2)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        first = await request(app, operation)
        assert first.status_code == 200
        retry = await request(app, operation)
        assert retry.status_code == 200
        assert retry.headers["X-Chat-Turn-Id"] == first.headers["X-Chat-Turn-Id"]
        assert b'"attempt":2' in retry.content
        async with maker() as db:
            turn = await db.scalar(select(ChatStreamTurn))
            assert (turn.status, turn.generation_job_id, turn.generation_attempt) == (
                "streaming",
                "job-1",
                2,
            )
            assert turn.terminal_event_id is None
            assert list(await db.scalars(select(ChattingHistory))) == []
        assert len(upstream.calls) == 2 and capacity.active == 0
    finally:
        settings.cache_clear()


async def test_late_retryable_failure_cannot_release_dispatch_slot(monkeypatch, maker):
    await setup(monkeypatch, maker)
    monkeypatch.setenv("CHAT_STREAM_MAX_UNFINISHED_PER_PAIR", "1")
    observed = []
    turn_id = None

    async def before_retry():
        await persist(maker, turn_id, terminal())
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            observed.append(
                (turn.status, turn.failure_retryable, turn.terminal_event_id)
            )
        rejected = await request(app, "messages", "new-id-at-cap")
        assert rejected.status_code == 503
        assert rejected.json()["detail"]["code"] == "CHAT_STREAM_CAPACITY_EXCEEDED"
        assert rejected.headers["Retry-After"] == "1"

    upstream = RetryUpstream(operation="messages", before_retry=before_retry)
    monkeypatch.setattr(
        conversation_stream.chat_svc, "generation_result", source_failure(upstream)
    )
    capacity = StreamCapacity(limit=3)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        first = await request(app, "messages")
        turn_id = first.headers["X-Chat-Turn-Id"]
        retry = await request(app, "messages")
        assert retry.status_code == 200
        assert observed == [("pending", True, 2)]
        async with maker() as db:
            rows = list(await db.scalars(select(ChatStreamTurn)))
            assert len(rows) == 1
            assert (rows[0].status, rows[0].generation_attempt) == ("streaming", 2)
        assert len(upstream.calls) == 2 and capacity.active == 0
    finally:
        settings.cache_clear()


@pytest.mark.parametrize(
    "retry_frame",
    [
        _accepted("different-job", attempt=2, event_id=3),
        _accepted(mode="worker", attempt=2, event_id=3),
        _accepted(attempt=3, event_id=3),
    ],
)
async def test_unobserved_retry_rejects_changed_identity_and_skipped_attempt(
    monkeypatch,
    maker,
    retry_frame,
):
    await setup(monkeypatch, maker)
    upstream = RetryUpstream(operation="messages", retry_frame=retry_frame)
    monkeypatch.setattr(
        conversation_stream.chat_svc, "generation_result", source_failure(upstream)
    )
    capacity = StreamCapacity(limit=2)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        first = await request(app, "messages")
        retry = await request(app, "messages")
        assert first.status_code == 200 and retry.status_code == 502
        async with maker() as db:
            turn = await db.scalar(select(ChatStreamTurn))
            assert (
                turn.generation_job_id,
                turn.generation_attempt,
                turn.execution_mode,
            ) == ("job-1", 1, "inline")
            assert list(await db.scalars(select(ChattingHistory))) == []
        assert capacity.active == 0
    finally:
        settings.cache_clear()


@pytest.mark.parametrize("ready", [True, False])
async def test_terminal_winner_cannot_be_replaced_by_later_accepted(
    monkeypatch, maker, ready
):
    await setup(monkeypatch, maker)
    turn_id = None

    async def before_retry():
        await persist(
            maker,
            turn_id,
            terminal(ready=ready, retryable=False, attempt=2, event_id=4),
        )

    upstream = RetryUpstream(operation="messages", before_retry=before_retry)
    monkeypatch.setattr(
        conversation_stream.chat_svc, "generation_result", source_failure(upstream)
    )
    capacity = StreamCapacity(limit=2)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        first = await request(app, "messages")
        turn_id = first.headers["X-Chat-Turn-Id"]
        retry = await request(app, "messages")
        assert retry.status_code == 200
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            assert (turn.status, turn.generation_attempt, turn.terminal_event_id) == (
                "completed" if ready else "failed",
                2,
                4,
            )
            assert len(list(await db.scalars(select(ChattingHistory)))) == (
                2 if ready else 0
            )
        assert capacity.active == 0
    finally:
        settings.cache_clear()


@pytest.mark.parametrize(
    "kind,expected", [("active", 409), ("unavailable", 503), ("missing", 503)]
)
async def test_existing_accepted_unknown_or_active_never_posts(
    monkeypatch, maker, kind, expected
):
    await setup(monkeypatch, maker)
    upstream = RetryUpstream(operation="messages")
    capacity = StreamCapacity(limit=2)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        first = await request(app, "messages")
        if kind == "active":
            result = source_failure(upstream, status="generating")
        else:

            async def result(*args):
                return (404, {}) if kind == "missing" else (None, None)

        monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", result)
        response = await request(app, "messages")
        assert response.status_code == expected
        assert response.json()["detail"]["retryable"] is True
        assert response.headers["Retry-After"] == "1"
        assert response.headers["X-Chat-Turn-Id"] == first.headers["X-Chat-Turn-Id"]
        assert len(upstream.calls) == 1 and capacity.active == 0
        async with maker() as db:
            turn = await db.scalar(select(ChatStreamTurn))
            assert (turn.status, turn.generation_attempt) == ("streaming", 1)
    finally:
        settings.cache_clear()


async def test_pending_retry_and_active_reconcile_claim_reuse_fixed_target(
    monkeypatch, maker
):
    from datetime import timedelta
    from uuid import uuid4

    from app.services.chat_stream.ledger import ChatStreamLedger

    await setup(monkeypatch, maker)
    upstream = RetryUpstream(operation="messages")
    capacity = StreamCapacity(limit=2)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        first = await request(app, "messages")
        turn_id = first.headers["X-Chat-Turn-Id"]
        await persist(maker, turn_id, terminal())
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            assert await ChatStreamLedger.mark_retry_submitted(db, turn=turn)
            turn.reconcile_claim_token = uuid4()
            turn.reconcile_lease_until = datetime.now(UTC) + timedelta(seconds=60)
            await db.commit()
        monkeypatch.setattr(
            conversation_stream.chat_svc, "generation_result", source_failure(upstream)
        )
        # A live claim may belong to a sweep that is about to fence target 2.
        # Dispatching over it could race that fence, so the retry waits.
        blocked = await request(app, "messages")
        assert blocked.status_code == 409
        assert blocked.json()["detail"]["code"] == "GENERATION_IN_PROGRESS"
        assert [call["target_attempt"] for call in upstream.calls] == [1]
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            turn.reconcile_lease_until = datetime.now(UTC) - timedelta(seconds=1)
            await db.commit()
        retry = await request(app, "messages")
        assert retry.status_code == 200
        assert [call["target_attempt"] for call in upstream.calls] == [1, 2]
        assert capacity.active == 0
    finally:
        settings.cache_clear()


async def test_initial_response_loss_repeats_target_one_when_source_missing(
    monkeypatch, maker
):
    await setup(monkeypatch, maker)

    class LostInitial(RetryUpstream):
        async def open_message(self, **kwargs):
            self.calls.append(kwargs)
            chunks = [] if len(self.calls) == 1 else [_accepted()]
            return ManagedUpstream(httpx.Response(200, stream=BytesStream(chunks)))

    async def missing(*args):
        return 404, {}

    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", missing)
    upstream = LostInitial(operation="messages")
    capacity = StreamCapacity(limit=2)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        first = await request(app, "messages")
        assert first.status_code == 502
        retry = await request(app, "messages")
        assert retry.status_code == 200
        assert retry.headers["X-Chat-Turn-Id"] == first.headers["X-Chat-Turn-Id"]
        assert [call["target_attempt"] for call in upstream.calls] == [1, 1]
        assert capacity.active == 0
    finally:
        settings.cache_clear()


async def test_duplicate_retry_commands_and_delayed_receipt_keep_target_two(
    monkeypatch, maker
):
    import asyncio

    from tests.test_conversation_stream_api import _finite_generation

    await setup(monkeypatch, maker)
    first_read = asyncio.Event()
    second_read = asyncio.Event()
    remote_started = asyncio.Event()
    release_first_receipt = asyncio.Event()
    read_count = 0

    async def source(chat, member_id, run_id, client_id):
        nonlocal read_count
        read_count += 1
        number = read_count
        body = _finite_generation(run_id=run_id, client_message_id=client_id)
        if number == 1:
            first_read.set()
            await second_read.wait()
        elif number == 2:
            # This read captured FAILED 1 before the first command won, but its
            # network response arrives after target 2 has already failed.
            second_read.set()
            await remote_started.wait()
        else:
            body["attempt"] = 2
            body["terminal"]["eventId"] = 4
        return 200, body

    class Commands(RetryUpstream):
        async def open_message(self, **kwargs):
            self.calls.append(kwargs)
            number = len(self.calls)
            if number == 1:
                frames = [_accepted()]
            else:
                assert kwargs["target_attempt"] == 2
                if number == 2:
                    remote_started.set()
                    await release_first_receipt.wait()
                frames = [
                    _accepted(attempt=2, event_id=3),
                    (
                        b'id: 4\nevent: failed\ndata: {"generationJobId":"job-1","turnNo":1,'
                        b'"attempt":2,"errorCode":"TEMP","retryable":true}\n\n'
                    ),
                ]
            return ManagedUpstream(httpx.Response(200, stream=BytesStream(frames)))

    upstream = Commands(operation="messages")
    capacity = StreamCapacity(limit=3)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", source)
    tasks = []
    try:
        initial = await request(app, "messages")
        first = asyncio.create_task(request(app, "messages"))
        tasks.append(first)
        await asyncio.wait_for(first_read.wait(), timeout=2)
        second = asyncio.create_task(request(app, "messages"))
        tasks.append(second)
        # The first command owns target 2 until Chat acknowledges it; the
        # duplicate does not send the same attempt a second time.
        replay = await asyncio.wait_for(second, timeout=2)
        assert replay.status_code == 409
        assert replay.json()["detail"]["code"] == "GENERATION_IN_PROGRESS"
        release_first_receipt.set()
        delayed = await asyncio.wait_for(first, timeout=2)
        assert delayed.status_code == 200
        assert {
            response.headers["X-Chat-Turn-Id"]
            for response in (initial, replay, delayed)
        } == {initial.headers["X-Chat-Turn-Id"]}
        assert [call["target_attempt"] for call in upstream.calls] == [1, 2]
        async with maker() as db:
            turn = await db.scalar(select(ChatStreamTurn))
            assert (turn.status, turn.generation_attempt, turn.terminal_event_id) == (
                "failed",
                2,
                4,
            )
            assert list(await db.scalars(select(ChattingHistory))) == []
        assert capacity.active == 0
    finally:
        release_first_receipt.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        settings.cache_clear()


async def test_preflight_cannot_spend_concurrent_new_failure_as_another_retry(
    monkeypatch, maker
):

    await setup(monkeypatch, maker)
    turn_id = None

    class Commands(RetryUpstream):
        async def open_message(self, **kwargs):
            self.calls.append(kwargs)
            target = kwargs.get("target_attempt", 1)
            return ManagedUpstream(
                httpx.Response(
                    200,
                    stream=BytesStream(
                        [_accepted(attempt=target, event_id=target * 2 - 1)]
                    ),
                )
            )

    upstream = Commands(operation="messages")
    capacity = StreamCapacity(limit=2)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        initial = await request(app, "messages")
        turn_id = initial.headers["X-Chat-Turn-Id"]
        await persist(maker, turn_id, terminal())

        async def source(chat, member_id, run_id, client_id):
            # This request captured pending FAILED 1. A concurrent target 2
            # finishes before the finite response and pair-lock reload return.
            old = await source_failure(upstream)(chat, member_id, run_id, client_id)
            await persist(maker, turn_id, terminal(attempt=2, event_id=4))
            return old

        monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", source)
        replay = await request(app, "messages")
        assert replay.status_code == 200
        assert [call["target_attempt"] for call in upstream.calls] == [1, 2]
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            assert (turn.status, turn.generation_attempt, turn.terminal_event_id) == (
                "failed",
                2,
                4,
            )
        assert capacity.active == 0
    finally:
        settings.cache_clear()


@pytest.mark.parametrize("ready", [True, False])
async def test_obsolete_accepted_receipt_returns_retryable_conflict_and_preserves_winner(
    monkeypatch, maker, ready
):
    from app.services.chat_stream.ledger import ChatStreamLedger

    await setup(monkeypatch, maker)

    class DelayedReceipt(RetryUpstream):
        async def open_message(self, **kwargs):
            self.calls.append(kwargs)
            async with maker() as db:
                turn_id = (await db.scalar(select(ChatStreamTurn))).id
            await persist(maker, turn_id, terminal())
            async with maker() as db:
                turn = await db.get(ChatStreamTurn, turn_id)
                await ChatStreamLedger.mark_retry_submitted(db, turn=turn)
                await db.commit()
            await persist(
                maker,
                turn_id,
                terminal(ready=ready, retryable=False, attempt=2, event_id=4),
            )
            return ManagedUpstream(
                httpx.Response(200, stream=BytesStream([_accepted()]))
            )

    upstream = DelayedReceipt(operation="messages")
    capacity = StreamCapacity(limit=1)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        response = await request(app, "messages")
        assert response.status_code == 409
        assert response.json()["detail"] == {"code": "GENERATION_IN_PROGRESS", "retryable": True}
        assert response.headers["Retry-After"] == "1"
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, response.headers["X-Chat-Turn-Id"])
            assert (
                turn.status,
                turn.generation_attempt,
                turn.last_event_id,
                turn.terminal_event_id,
            ) == ("completed" if ready else "failed", 2, 4, 4)
            assert len(list(await db.scalars(select(ChattingHistory)))) == (
                2 if ready else 0
            )
        assert capacity.active == 0
    finally:
        settings.cache_clear()


@pytest.mark.parametrize(
    "confirmed_closed,barrier",
    [(False, False), (False, True), (True, False), (True, True)],
)
async def test_only_confirmed_closed_run_can_retire_exact_pending_retry(
    monkeypatch, maker, confirmed_closed, barrier
):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.services.chat_stream.ledger import ChatStreamLedger
    from app.services.chat_stream.retrieval import reconcile_turns_detailed
    from datetime import datetime, UTC, timedelta
    from app.services.conversation import finalization as f

    await setup(monkeypatch, maker)
    upstream = RetryUpstream(operation="messages")
    app, settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        session_factory=maker,
    )
    try:
        initial = await request(app, "messages")
        turn_id = initial.headers["X-Chat-Turn-Id"]
        await persist(maker, turn_id, terminal())
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            await ChatStreamLedger.mark_retry_submitted(db, turn=turn)
            run = await db.get(ChatRunFinalization, "run-1")
            run.force_finalize = barrier
            run.state, run.last_error_code = 'pending', 'GENERATION_PENDING'
            run.available_at = datetime.now(UTC) + timedelta(seconds=30)
            await db.commit()
        monkeypatch.setattr(
            conversation_stream.chat_svc, "generation_result", source_failure(upstream)
        )
        result = await reconcile_turns_detailed(
            make_chat(),
            maker, turn_ids=[turn_id], confirmed_closed=confirmed_closed
        )
        retired = confirmed_closed and barrier
        assert result.unfinished is not retired
        async with maker() as db:
            run = await db.get(ChatRunFinalization, 'run-1')
            assert (f._utc(run.available_at) <= datetime.now(UTC)) is retired
            turn = await db.get(ChatStreamTurn, turn_id)
            assert (
                turn.status,
                turn.generation_attempt,
                turn.terminal_event_id,
                turn.failure_code,
            ) == ("failed" if retired else "pending", 1, 2, "CLIENT_DISCONNECTED")
            assert (
                turn.reconcile_claim_token is None
                and turn.reconcile_lease_until is None
            )
            assert list(await db.scalars(select(ChattingHistory))) == []
    finally:
        settings.cache_clear()


async def test_closed_retry_retirement_cannot_erase_newer_accepted_claim_winner(
    monkeypatch, maker
):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.services.chat_stream.ledger import ChatStreamLedger
    from app.services.chat_stream.retrieval import reconcile_turns_detailed

    await setup(monkeypatch, maker)
    upstream = RetryUpstream(operation="messages")
    app, settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        session_factory=maker,
    )
    try:
        initial = await request(app, "messages")
        turn_id = initial.headers["X-Chat-Turn-Id"]
        await persist(maker, turn_id, terminal())
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            await ChatStreamLedger.mark_retry_submitted(db, turn=turn)
            (await db.get(ChatRunFinalization, "run-1")).force_finalize = True
            await db.commit()

        async def source(chat, member_id, run_id, client_id):
            old = await source_failure(upstream)(chat, member_id, run_id, client_id)
            # An already-admitted target's delayed receipt wins after the
            # closure sweep took its claim and before that stale read returns.
            async with maker() as db:
                await ChatStreamLedger.record_accepted(
                    db,
                    turn_id=turn_id,
                    event_id=3,
                    generation_job_id="job-1",
                    attempt=2,
                    execution_mode=GenerationExecutionMode.INLINE,
                )
                await db.commit()
            return old

        monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", source)
        result = await reconcile_turns_detailed(
            make_chat(),
            maker, turn_ids=[turn_id], confirmed_closed=True
        )
        assert result.unfinished
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            assert (
                turn.status,
                turn.generation_attempt,
                turn.last_event_id,
                turn.terminal_event_id,
            ) == ("streaming", 2, 3, None)
            assert turn.reconcile_claim_token is None and turn.failure_code is None
            assert list(await db.scalars(select(ChattingHistory))) == []
    finally:
        settings.cache_clear()


@pytest.mark.parametrize("known_attempt", [0, 1])
async def test_historical_attempt_gap_is_not_invented_or_dispatched(
    monkeypatch, maker, known_attempt
):
    await setup(monkeypatch, maker)

    class Initial(RetryUpstream):
        async def open_message(self, **kwargs):
            self.calls.append(kwargs)
            return ManagedUpstream(
                httpx.Response(
                    200, stream=BytesStream([_accepted()] if known_attempt else [])
                )
            )

    upstream = Initial(operation="messages")
    app, settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        session_factory=maker,
    )
    try:
        await request(app, "messages")

        async def source(chat, member_id, run_id, client_id):
            status, body = await source_failure(upstream)(chat, member_id, run_id, client_id)
            body["attempt"] = 2
            body["terminal"]["eventId"] = 4
            return status, body

        monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", source)
        response = await request(app, "messages")
        assert response.status_code == 503
        assert response.json()["detail"]["code"] == "CHAT_HISTORY_INVALID_RESULT"
        assert len(upstream.calls) == 1
        async with maker() as db:
            turn = await db.scalar(select(ChatStreamTurn))
            assert (
                turn.generation_attempt == known_attempt
                and turn.terminal_event_id is None
            )
    finally:
        settings.cache_clear()


async def test_initial_unknown_command_replays_discovered_failed_one_before_any_retry(
    monkeypatch, maker
):
    await setup(monkeypatch, maker)

    class InitialLost(RetryUpstream):
        async def open_message(self, **kwargs):
            self.calls.append(kwargs)
            chunks = (
                []
                if len(self.calls) == 1
                else [_accepted(attempt=kwargs["target_attempt"])]
            )
            return ManagedUpstream(httpx.Response(200, stream=BytesStream(chunks)))

    upstream = InitialLost(operation="messages")
    capacity = StreamCapacity(limit=1)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        first = await request(app, "messages")
        assert first.status_code == 502
        monkeypatch.setattr(
            conversation_stream.chat_svc, "generation_result", source_failure(upstream)
        )
        replay = await request(app, "messages")
        assert replay.status_code == 200
        assert [call["target_attempt"] for call in upstream.calls] == [1, 1]
        async with maker() as db:
            turn = await db.scalar(select(ChatStreamTurn))
            assert (turn.status, turn.generation_attempt, turn.terminal_event_id) == (
                "failed",
                1,
                2,
            )
            assert list(await db.scalars(select(ChattingHistory))) == []
        assert capacity.active == 0
    finally:
        settings.cache_clear()


async def test_barrier_allows_replay_after_finite_ready_refresh_of_stale_streaming(
    monkeypatch, maker
):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from tests.test_conversation_stream_api import _finite_generation

    await setup(monkeypatch, maker)
    upstream = RetryUpstream(operation="messages", retry_frame=_accepted())
    capacity = StreamCapacity(limit=1)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        initial = await request(app, "messages")
        async with maker() as db:
            (await db.get(ChatRunFinalization, "run-1")).force_finalize = True
            await db.commit()

        async def source(chat, member_id, run_id, client_id):
            return 200, _finite_generation(
                run_id=run_id, client_message_id=client_id, ready=True
            )

        monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", source)
        replay = await request(app, "messages")
        assert replay.status_code == 200
        assert replay.headers["X-Chat-Turn-Id"] == initial.headers["X-Chat-Turn-Id"]
        assert [call["target_attempt"] for call in upstream.calls] == [1, 1]
        async with maker() as db:
            turn = await db.scalar(select(ChatStreamTurn))
            assert (turn.status, turn.generation_attempt, turn.terminal_event_id) == (
                "completed",
                1,
                2,
            )
            assert len(list(await db.scalars(select(ChattingHistory)))) == 2
        assert capacity.active == 0
    finally:
        settings.cache_clear()


async def test_end_barrier_without_remote_closure_does_not_release_retry_intent(
    monkeypatch, maker
):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.services.chat_stream.ledger import ChatStreamLedger

    await setup(monkeypatch, maker)
    upstream = RetryUpstream(operation="messages")
    capacity = StreamCapacity(limit=1)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        initial = await request(app, "messages")
        turn_id = initial.headers["X-Chat-Turn-Id"]
        await persist(maker, turn_id, terminal())
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            await ChatStreamLedger.mark_retry_submitted(db, turn=turn)
            (await db.get(ChatRunFinalization, "run-1")).force_finalize = True
            await db.commit()
        monkeypatch.setattr(
            conversation_stream.chat_svc, "generation_result", source_failure(upstream)
        )
        rejected = await request(app, "messages")
        assert rejected.status_code == 409
        assert rejected.json()["detail"]["code"] == "CALL_FINALIZATION_IN_PROGRESS"
        assert len(upstream.calls) == 1 and capacity.active == 0
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            assert (turn.status, turn.generation_attempt, turn.terminal_event_id) == (
                "pending",
                1,
                2,
            )
    finally:
        settings.cache_clear()


@pytest.mark.parametrize("attempt,status", [(1, 200), (2, 502)])
async def test_terminal_only_opening_must_match_dispatched_target(
    monkeypatch, maker, attempt, status
):
    await setup(monkeypatch, maker)

    async def ensure(*args):
        return "run-1"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run", ensure)

    class Prepared(RetryUpstream):
        async def open_opening(self, **kwargs):
            self.calls.append(kwargs)
            data = {
                "generationJobId": "job-1",
                "turnNo": 0,
                "attempt": attempt,
                "source": "pinned",
                "executionMode": "inline",
                "segments": [{"segmentId": "s1", "text": "hello"}],
            }
            frame = f"id: 2\nevent: output_ready\ndata: {json.dumps(data)}\n\n".encode()
            return ManagedUpstream(httpx.Response(200, stream=BytesStream([frame])))

    upstream = Prepared(operation="opening")
    capacity = StreamCapacity(limit=1)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        response = await request(app, "opening")
        assert response.status_code == status
        assert upstream.calls[0]["target_attempt"] == 1
        if status == 502:
            assert response.json()["detail"]["code"] == "UPSTREAM_PROTOCOL_ERROR"
        assert capacity.active == 0
        async with maker() as db:
            turn = await db.scalar(select(ChatStreamTurn))
            assert turn.generation_attempt == 0 and turn.terminal_event_id is None
            assert list(await db.scalars(select(ChattingHistory))) == []
    finally:
        settings.cache_clear()


@pytest.mark.parametrize("locally_failed", [False, True])
async def test_nonretryable_failed_terminal_replays_behind_end_barrier(
    monkeypatch, maker, locally_failed
):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization

    await setup(monkeypatch, maker)
    upstream = RetryUpstream(operation="messages", retry_frame=_accepted())
    capacity = StreamCapacity(limit=1)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        initial = await request(app, "messages")
        turn_id = initial.headers["X-Chat-Turn-Id"]
        if locally_failed:
            await persist(maker, turn_id, terminal(retryable=False))
        async with maker() as db:
            (await db.get(ChatRunFinalization, "run-1")).force_finalize = True
            await db.commit()
        monkeypatch.setattr(
            conversation_stream.chat_svc,
            "generation_result",
            source_failure(upstream, retryable=False),
        )
        replay = await request(app, "messages")
        assert replay.status_code == 200
        assert replay.headers["X-Chat-Turn-Id"] == turn_id
        assert [call["target_attempt"] for call in upstream.calls] == [1, 1]
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            assert (
                turn.status,
                turn.generation_attempt,
                turn.terminal_event_id,
                turn.failure_retryable,
            ) == ("failed", 1, 2, False)
            assert list(await db.scalars(select(ChattingHistory))) == []
        assert capacity.active == 0
    finally:
        settings.cache_clear()
