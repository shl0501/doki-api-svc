"""An attempt Chat never acknowledged is settled by fencing, never by guessing.

The request that chose a target attempt fences it whenever its POST does not
lead to a recorded `accepted`. The sweep fences a pending turn whose finite
read still shows no target attempt. Both bind the fenced result through the
ordinary terminal path, so the API turn and Chat agree on that attempt.
"""

# ruff: noqa: F811 -- imported pytest fixture is injected by parameter name

import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy import select

from app.api.routes import conversation_stream
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.services.character import chat_svc_recovery
from app.services.character.chat_svc_lifecycle import LifecycleTransportError
from app.services.chat_stream import retrieval
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.ledger import ChatStreamLedger, user_message_fingerprint
from app.services.chat_stream.upstream import ManagedUpstream
from tests.test_chat_stream_accepted_recovery import setup
from tests.test_chat_stream_retry_race import persist, terminal
from tests.test_conversation_stream_api import (
    BlockingBeforeAcceptedStream,
    BytesStream,
    _accepted,
    _request,
    _stream_app,
    maker,  # noqa: F401 -- shared pytest fixture
)
from tests.chat_clients import make_chat

FINGERPRINT = user_message_fingerprint("hello")


def fenced_body(run_id, client_id, *, attempt=1, opening=False, job_id="job-1",
                code="GENERATION_NOT_ADMITTED", ready=False, user_message=""):
    turn_no = 0 if opening else 1
    data = (
        {"segments": [{"segmentId": "s1", "text": "canonical"}]}
        | ({"source": "generated"} if opening else {})
        if ready
        else {"errorCode": code, "retryable": True}
    )
    return {
        "runId": run_id,
        "clientMessageId": client_id,
        "generationJobId": job_id,
        "turnNo": turn_no,
        "attempt": attempt,
        "executionMode": "inline",
        "status": "ready" if ready else "failed",
        "userMessage": None if opening else user_message,
        "userMessageFingerprint": None if opening else FINGERPRINT,
        "terminal": {
            "eventId": 7,
            "eventType": "output_ready" if ready else "failed",
            "occurredAt": "2026-10-25T00:00:00Z",
            "data": {"turnNo": turn_no, "attempt": attempt, **data},
        },
    }


class Fence:
    """Chat's fence: records each call and answers with one fixed outcome."""

    def __init__(self, outcome="not_admitted", **body):
        self.outcome = outcome
        self.body = body
        self.calls = []

    async def __call__(self, chat, member_id, run_id, client_message_id, *, target_attempt,
                       operation_kind, user_message_fingerprint=None):
        self.calls.append(dict(
            member_id=member_id, run_id=run_id, client_message_id=client_message_id,
            target_attempt=target_attempt, operation_kind=operation_kind,
            user_message_fingerprint=user_message_fingerprint,
        ))
        if self.outcome == "transport":
            return None, None
        if self.outcome == "missing":
            return 404, None
        return 200, fenced_body(
            run_id, client_message_id, attempt=target_attempt,
            opening=operation_kind == "opening", **self.body,
        )


def install(monkeypatch, fence):
    monkeypatch.setattr(chat_svc_recovery, "fence_generation", fence)
    return fence


async def only_turn(maker):
    async with maker() as db:
        return await db.scalar(select(ChatStreamTurn))


class Upstream:
    """One POST outcome for every call; `calls` keeps the targets sent."""

    def __init__(self, *, status_code=200, chunks=(), error=None, stream_type=BytesStream):
        self.status_code = status_code
        self.chunks = list(chunks)
        self.error = error
        self.stream_type = stream_type
        self.calls = []
        self.streams = []

    async def open_message(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        stream = self.stream_type(self.chunks)
        self.streams.append(stream)
        return ManagedUpstream(httpx.Response(
            self.status_code, stream=stream, headers={"Content-Type": "text/event-stream"},
        ))

    open_opening = open_message


async def post(app, operation="messages", client_id="fence-1"):
    return await _request(
        app, "POST", f"/api/v1/conversations/luna/{operation}:stream",
        json={"message": "hello", "client_message_id": client_id}
        if operation == "messages" else {},
    )


# ── transport ────────────────────────────────────────────────────────────────


async def test_fence_transport_sends_attempt_identity_and_reads_like_a_point_read(monkeypatch):
    chat = make_chat()
    request = AsyncMock(return_value=({"runId": "run-1"}, 200))
    monkeypatch.setattr(chat_svc_recovery, "_request", request)
    assert await chat_svc_recovery.fence_generation(
        chat,
        42, "run-1", "client-1", target_attempt=2, operation_kind="message",
        user_message_fingerprint=FINGERPRINT,
    ) == (200, {"runId": "run-1"})
    request.assert_awaited_once_with(
        chat,
        "/internal/generations:fence",
        {"ownerId": "42", "runId": "run-1", "clientMessageId": "client-1",
         "targetAttempt": 2, "operationKind": "message",
         "userMessageFingerprint": FINGERPRINT},
        expected_status=(200, 404, 409), with_status=True, max_bytes=1024 * 1024,
    )

    request = AsyncMock(return_value=({"detail": {}}, 409))
    monkeypatch.setattr(chat_svc_recovery, "_request", request)
    assert await chat_svc_recovery.fence_generation(
        chat,
        42, "run-1", "opening:x", target_attempt=1, operation_kind="opening",
    ) == (409, None)
    assert "userMessageFingerprint" not in request.await_args.args[2]

    monkeypatch.setattr(chat_svc_recovery, "_request", AsyncMock(
        side_effect=LifecycleTransportError("down")))
    assert await chat_svc_recovery.fence_generation(
        chat,
        42, "run-1", "client-1", target_attempt=1, operation_kind="message",
        user_message_fingerprint=FINGERPRINT,
    ) == (None, None)


@pytest.mark.parametrize("kwargs", [
    dict(target_attempt=0, operation_kind="message", user_message_fingerprint=FINGERPRINT),
    dict(target_attempt=True, operation_kind="message", user_message_fingerprint=FINGERPRINT),
    dict(target_attempt=1, operation_kind="message"),
    dict(target_attempt=1, operation_kind="opening", user_message_fingerprint=FINGERPRINT),
    dict(target_attempt=1, operation_kind="worker", user_message_fingerprint=FINGERPRINT),
])
async def test_invalid_fence_request_does_no_io(monkeypatch, kwargs):
    request = AsyncMock()
    monkeypatch.setattr(chat_svc_recovery, "_request", request)
    with pytest.raises(ValueError):
        await chat_svc_recovery.fence_generation(make_chat(), 42, "run-1", "client-1", **kwargs)
    request.assert_not_awaited()


# ── message identity ─────────────────────────────────────────────────────────


def _message_turn(**kwargs):
    return ChatStreamTurn(
        member_id=42, character_id=1, chatting_room_id=1, client_message_id="c1",
        chat_svc_run_id="run-1", operation_kind="message", **kwargs,
    )


@pytest.mark.parametrize("stored", ["fingerprint", "legacy_text"])
def test_fingerprint_identifies_a_fenced_job_whose_text_is_unknown(stored):
    turn = _message_turn(user_message="", user_message_fingerprint=FINGERPRINT) \
        if stored == "fingerprint" else _message_turn(user_message="hello")
    body = fenced_body("run-1", "c1")
    assert retrieval._terminal_frame(turn, body) is not None
    with pytest.raises(ValueError):
        retrieval._terminal_frame(turn, body | {"userMessageFingerprint": "0" * 64})
    # A body without the field is still matched by its text, as before.
    legacy = {key: value for key, value in body.items() if key != "userMessageFingerprint"}
    with pytest.raises(ValueError):
        retrieval._terminal_frame(turn, legacy)
    assert retrieval._terminal_frame(turn, legacy | {"userMessage": "  hello "}) is not None


# ── request path ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("fence_ok", [True, False], ids=["fenced", "fence-down"])
@pytest.mark.parametrize("case", ["non_200", "connect_error", "ended_before_accepted"])
async def test_unaccepted_post_fences_its_target_without_changing_public_error(
    monkeypatch, maker, case, fence_ok
):
    await setup(monkeypatch, maker)
    upstream = {
        "non_200": Upstream(status_code=503),
        "connect_error": Upstream(error=conversation_stream.ChatStreamUnavailable("down")),
        "ended_before_accepted": Upstream(chunks=[b": keepalive\n\n"]),
    }[case]
    fence = install(monkeypatch, Fence("not_admitted" if fence_ok else "transport"))
    capacity = StreamCapacity(limit=1)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        response = await post(app)
    finally:
        settings.cache_clear()

    # The client sees the same error whether or not the fence answered.
    assert (response.status_code, response.json()["detail"]["code"]) == {
        "non_200": (502, "CHAT_STREAM_UNAVAILABLE"),
        "connect_error": (502, "CHAT_STREAM_UNAVAILABLE"),
        "ended_before_accepted": (502, "UPSTREAM_PROTOCOL_ERROR"),
    }[case]
    assert capacity.active == 0
    assert fence.calls == [dict(
        member_id=42, run_id="run-1", client_message_id="fence-1", target_attempt=1,
        operation_kind="message", user_message_fingerprint=FINGERPRINT,
    )]
    turn = await only_turn(maker)
    if fence_ok:
        assert (turn.status, turn.generation_attempt, turn.generation_job_id,
                turn.failure_code, turn.failure_retryable, turn.terminal_event_id) == (
            "failed", 1, "job-1", "GENERATION_NOT_ADMITTED", True, 7)
    else:
        # Nothing is known: the turn waits for the sweep to fence it again.
        assert (turn.status, turn.generation_attempt, turn.generation_job_id) == (
            "pending", 0, None)


async def test_disconnect_before_accepted_fences_after_closing_upstream(monkeypatch, maker):
    await setup(monkeypatch, maker)
    waiting = asyncio.Event()
    disconnect = asyncio.Event()

    class Waiting(BlockingBeforeAcceptedStream):
        async def __aiter__(self):
            waiting.set()
            async for chunk in super().__aiter__():
                yield chunk

    upstream = Upstream(stream_type=Waiting)
    closed_at_fence = []
    inner = Fence()

    async def fence(*args, **kwargs):
        closed_at_fence.append(upstream.streams[0].closed)
        return await inner(*args, **kwargs)

    install(monkeypatch, fence)
    capacity = StreamCapacity(limit=1)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    from starlette.requests import ClientDisconnect
    from app.api.schemas.chat_stream import ChatStreamRequest
    from tests.test_conversation_stream_api import _asgi_request

    async def receive():
        await disconnect.wait()
        return {"type": "http.disconnect"}

    request = _asgi_request(
        app, method="POST", path="/api/v1/conversations/luna/messages:stream",
        receive=receive,
    )
    task = asyncio.create_task(conversation_stream.stream_message(
        request, clients=request.app.state.clients, character_ref="luna",
        body=ChatStreamRequest(message="hello", client_message_id="fence-1"),
        member_id=42,
    ))
    try:
        await asyncio.wait_for(waiting.wait(), timeout=5)
        disconnect.set()
        with pytest.raises(ClientDisconnect):
            await asyncio.wait_for(task, timeout=5)
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        settings.cache_clear()

    assert closed_at_fence == [True]
    assert capacity.active == 0
    turn = await only_turn(maker)
    assert (turn.status, turn.failure_code, turn.generation_attempt) == (
        "failed", "GENERATION_NOT_ADMITTED", 1)


async def test_failure_before_post_fences_the_chosen_target(monkeypatch, maker):
    """Capacity lost after the target was chosen: nothing was sent, still settle it."""
    await setup(monkeypatch, maker)
    upstream = Upstream(chunks=[_accepted()])
    fence = install(monkeypatch, Fence())
    capacity = StreamCapacity(limit=1, stream_limit=1)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )

    async def exhausted(lease):
        from app.services.chat_stream.capacity import ChatStreamCapacityExceeded

        raise ChatStreamCapacityExceeded

    monkeypatch.setattr(conversation_stream, "_promote_request_lease", exhausted)
    try:
        response = await post(app)
    finally:
        settings.cache_clear()
    assert response.status_code == 503
    assert upstream.calls == []
    assert [call["target_attempt"] for call in fence.calls] == [1]
    assert (await only_turn(maker)).failure_code == "GENERATION_NOT_ADMITTED"


async def test_fence_returning_the_admitted_job_binds_its_terminal(monkeypatch, maker):
    """Another replica admitted the attempt: fence changes nothing, the turn binds it."""
    await setup(monkeypatch, maker)
    upstream = Upstream(error=conversation_stream.ChatStreamUnavailable("down"))
    install(monkeypatch, Fence(ready=True, job_id="job-admitted", user_message="hello"))
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=StreamCapacity(limit=1), session_factory=maker
    )
    try:
        response = await post(app)
    finally:
        settings.cache_clear()
    assert response.status_code == 502
    turn = await only_turn(maker)
    assert (turn.status, turn.generation_job_id, turn.generation_attempt,
            turn.terminal_event_id) == ("completed", "job-admitted", 1, 7)
    async with maker() as db:
        rows = list(await db.scalars(select(ChattingHistory.chat_segment_index)))
    assert sorted(rows) == [-1, 0]


async def test_opening_fence_sends_no_fingerprint(monkeypatch, maker):
    await setup(monkeypatch, maker)

    async def ensure(*args):
        return "run-1"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run", ensure)
    upstream = Upstream(error=conversation_stream.ChatStreamUnavailable("down"))
    fence = install(monkeypatch, Fence())
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=StreamCapacity(limit=1), session_factory=maker
    )
    try:
        response = await post(app, "opening")
    finally:
        settings.cache_clear()
    assert response.status_code == 502
    assert [(c["operation_kind"], c["target_attempt"], c["user_message_fingerprint"])
            for c in fence.calls] == [("opening", 1, None)]
    turn = await only_turn(maker)
    assert (turn.operation_kind, turn.status, turn.failure_code) == (
        "opening", "failed", "GENERATION_NOT_ADMITTED")


async def test_retry_after_not_admitted_dispatches_the_next_attempt(monkeypatch, maker):
    await setup(monkeypatch, maker)

    class LostThenAccepted(Upstream):
        async def open_message(self, **kwargs):
            if not self.calls:
                self.calls.append(kwargs)
                raise conversation_stream.ChatStreamUnavailable("down")
            self.chunks = [_accepted(attempt=2, event_id=8)]
            return await super().open_message(**kwargs)

    upstream = LostThenAccepted()
    install(monkeypatch, Fence())

    async def stored(chat, member_id, run_id, client_id):
        return 200, fenced_body(run_id, client_id)

    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", stored)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=StreamCapacity(limit=1), session_factory=maker
    )
    try:
        first = await post(app)
        retry = await post(app)
    finally:
        settings.cache_clear()
    assert (first.status_code, retry.status_code) == (502, 200)
    assert [call["target_attempt"] for call in upstream.calls] == [1, 2]
    turn = await only_turn(maker)
    assert (turn.status, turn.generation_attempt) == ("streaming", 2)


# ── sweep ────────────────────────────────────────────────────────────────────


async def test_k1_unadmitted_first_command_on_active_run_is_fenced_by_sweep(
    monkeypatch, maker
):
    """K1 (dev, 10-25): chat answered 503, so attempt 0 was never admitted while
    the run stayed ACTIVE, and the turn stayed pending (here: the fence was down)."""
    await setup(monkeypatch, maker)
    install(monkeypatch, Fence("transport"))
    app, settings = _stream_app(
        monkeypatch, upstream=Upstream(status_code=503),
        capacity=StreamCapacity(limit=1), session_factory=maker,
    )
    try:
        assert (await post(app)).status_code == 502
    finally:
        settings.cache_clear()
    turn = await only_turn(maker)
    assert (turn.status, turn.generation_attempt, turn.chat_svc_run_id) == (
        "pending", 0, "run-1")

    async def missing(*args, **kwargs):
        return 404, None

    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", missing)
    # Before: a finite read only ever says "no job yet"; the turn never settles.
    install(monkeypatch, Fence("missing"))
    assert (await retrieval.reconcile_turns_detailed(
        make_chat(),
        maker, member_id=42, strict=False)).unfinished
    assert (await only_turn(maker)).status == "pending"

    fence = install(monkeypatch, Fence())
    # The miss backoff above delays the next background pass; a targeted
    # sweep (as a waiting call start runs) checks the row now.
    result = await retrieval.reconcile_turns_detailed(
        make_chat(),
        maker, turn_ids=[turn.id], strict=False)
    assert not result.unfinished
    assert [call["target_attempt"] for call in fence.calls] == [1]
    turn = await only_turn(maker)
    assert (turn.status, turn.generation_attempt, turn.failure_code,
            turn.failure_retryable) == ("failed", 1, "GENERATION_NOT_ADMITTED", True)
    assert turn.reconcile_claim_token is None


async def test_sweep_fences_a_pending_retry_still_showing_its_old_failure(
    monkeypatch, maker
):
    from tests.test_chat_stream_retry_race import RetryUpstream, source_failure

    await setup(monkeypatch, maker)
    app, settings = _stream_app(
        monkeypatch, upstream=RetryUpstream(operation="messages"),
        capacity=StreamCapacity(limit=1), session_factory=maker,
    )
    try:
        turn_id = (await post(app)).headers["X-Chat-Turn-Id"]
    finally:
        settings.cache_clear()
    await persist(maker, turn_id, terminal())
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert await ChatStreamLedger.mark_retry_submitted(db, turn=turn)
        await db.commit()
    monkeypatch.setattr(
        conversation_stream.chat_svc, "generation_result", source_failure(None))
    fence = install(monkeypatch, Fence())

    result = await retrieval.reconcile_turns_detailed(make_chat(), maker, turn_ids=[turn_id])
    assert not result.unfinished
    assert [call["target_attempt"] for call in fence.calls] == [2]
    turn = await only_turn(maker)
    assert (turn.status, turn.generation_attempt, turn.failure_code,
            turn.terminal_event_id) == ("failed", 2, "GENERATION_NOT_ADMITTED", 7)


async def test_sweep_leaves_an_admitted_generating_attempt_to_its_terminal(
    monkeypatch, maker
):
    await setup(monkeypatch, maker)
    install(monkeypatch, Fence("transport"))
    app, settings = _stream_app(
        monkeypatch, upstream=Upstream(status_code=503),
        capacity=StreamCapacity(limit=1), session_factory=maker,
    )
    try:
        await post(app)
    finally:
        settings.cache_clear()

    async def missing(*args, **kwargs):
        return 404, None

    async def generating(chat, member_id, run_id, client_message_id, **kwargs):
        body = fenced_body(run_id, client_message_id, user_message="hello")
        return 200, body | {"status": "generating", "terminal": None}

    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", missing)
    monkeypatch.setattr(chat_svc_recovery, "fence_generation", generating)
    assert (await retrieval.reconcile_turns_detailed(
        make_chat(),
        maker, member_id=42, strict=False)).unfinished
    turn = await only_turn(maker)
    assert (turn.status, turn.generation_attempt) == ("pending", 0)


async def test_closed_run_404_keeps_existing_retirement_without_fence(monkeypatch, maker):
    from app.models.chatting.chat_run_finalization import ChatRunFinalization

    await setup(monkeypatch, maker)
    install(monkeypatch, Fence("transport"))
    app, settings = _stream_app(
        monkeypatch, upstream=Upstream(status_code=503),
        capacity=StreamCapacity(limit=1), session_factory=maker,
    )
    try:
        await post(app)
    finally:
        settings.cache_clear()
    async with maker() as db:
        run = await db.get(ChatRunFinalization, "run-1")
        run.force_finalize = True
        await db.commit()

    async def missing(*args, **kwargs):
        return 404, None

    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", missing)
    fence = install(monkeypatch, Fence())
    await retrieval.reconcile_turns_detailed(
        make_chat(),
        maker, member_id=42, strict=False, confirmed_closed=True)
    assert fence.calls == []
    turn = await only_turn(maker)
    assert (turn.status, turn.failure_code, turn.failure_retryable) == (
        "failed", "RUN_CLOSED_BEFORE_ACCEPTED", False)


# ── dispatch claim ───────────────────────────────────────────────────────────
#
# The request that sends an attempt owns the turn's reconcile claim from the
# commit that makes the turn sweepable until Chat acknowledges the attempt or
# the request gives it back. No sweep can fence an attempt still in flight.


async def _failed_post_leaves_pending(monkeypatch, maker):
    """A POST that Chat never answered, while the fence is down (K1 shape)."""
    await setup(monkeypatch, maker)
    install(monkeypatch, Fence("transport"))
    app, settings = _stream_app(
        monkeypatch, upstream=Upstream(status_code=503),
        capacity=StreamCapacity(limit=1), session_factory=maker,
    )
    try:
        assert (await post(app)).status_code == 502
    finally:
        settings.cache_clear()
    return await only_turn(maker)


async def test_sweep_skips_a_turn_whose_post_is_still_in_flight(monkeypatch, maker):
    await setup(monkeypatch, maker)
    waiting = asyncio.Event()

    class Waiting(BlockingBeforeAcceptedStream):
        async def __aiter__(self):
            waiting.set()
            async for chunk in super().__aiter__():
                yield chunk

    upstream = Upstream(stream_type=Waiting)
    fence = install(monkeypatch, Fence())

    async def missing(*args, **kwargs):
        return 404, None

    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", missing)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=StreamCapacity(limit=1), session_factory=maker
    )
    task = asyncio.create_task(post(app))
    try:
        await asyncio.wait_for(waiting.wait(), timeout=5)
        held = await only_turn(maker)
        assert held.reconcile_claim_token is not None
        for kwargs in (dict(member_id=42), dict(turn_ids=[held.id])):
            result = await retrieval.reconcile_turns_detailed(make_chat(), maker, strict=False, **kwargs)
            assert result.checked == 0
        from app.services.conversation.event_driven_recovery import recover_due_turns
        assert await recover_due_turns(make_chat(), maker) == 0
        assert fence.calls == []
        turn = await only_turn(maker)
        assert (turn.status, turn.reconcile_claim_token) == ("pending", held.reconcile_claim_token)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        settings.cache_clear()


async def test_accepted_releases_the_dispatch_claim(monkeypatch, maker):
    await setup(monkeypatch, maker)
    app, settings = _stream_app(
        monkeypatch, upstream=Upstream(chunks=[_accepted()]),
        capacity=StreamCapacity(limit=1), session_factory=maker,
    )
    try:
        assert (await post(app)).status_code == 200
    finally:
        settings.cache_clear()
    turn = await only_turn(maker)
    assert (turn.status, turn.reconcile_claim_token, turn.reconcile_lease_until) == (
        "streaming", None, None)


@pytest.mark.parametrize("case", ["non_200", "transport_fence", "disconnect"])
async def test_unaccepted_post_hands_its_claim_back_to_the_sweep(monkeypatch, maker, case):
    if case == "disconnect":
        await test_disconnect_before_accepted_fences_after_closing_upstream(monkeypatch, maker)
        turn = await only_turn(maker)
    elif case == "non_200":
        await setup(monkeypatch, maker)
        install(monkeypatch, Fence())
        app, settings = _stream_app(
            monkeypatch, upstream=Upstream(status_code=503),
            capacity=StreamCapacity(limit=1), session_factory=maker,
        )
        try:
            await post(app)
        finally:
            settings.cache_clear()
        turn = await only_turn(maker)
    else:
        turn = await _failed_post_leaves_pending(monkeypatch, maker)
    assert (turn.reconcile_claim_token, turn.reconcile_lease_until) == (None, None)
    if case == "transport_fence":
        # Still pending and due at once: the very next background pass fences it.
        assert turn.reconcile_available_at.year == 1970

        async def missing(*args, **kwargs):
            return 404, None

        monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", missing)
        fence = install(monkeypatch, Fence())
        result = await retrieval.reconcile_turns_detailed(make_chat(), maker, member_id=42, strict=False)
        assert result.checked == 1 and not result.unfinished
        assert [call["target_attempt"] for call in fence.calls] == [1]


async def test_a_dead_dispatcher_lease_expires_into_the_sweep_fence(monkeypatch, maker):
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    turn = await _failed_post_leaves_pending(monkeypatch, maker)
    async with maker() as db:
        row = await db.get(ChatStreamTurn, turn.id)
        # The request died before releasing: its claim is still live.
        row.reconcile_claim_token = uuid4()
        row.reconcile_lease_until = datetime.now(UTC) + timedelta(seconds=60)
        row.reconcile_available_at = row.reconcile_lease_until
        await db.commit()

    async def missing(*args, **kwargs):
        return 404, None

    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", missing)
    fence = install(monkeypatch, Fence())
    assert (await retrieval.reconcile_turns_detailed(
        make_chat(),
        maker, turn_ids=[turn.id], strict=False)).checked == 0
    assert fence.calls == []
    async with maker() as db:
        row = await db.get(ChatStreamTurn, turn.id)
        row.reconcile_lease_until = datetime.now(UTC) - timedelta(seconds=1)
        row.reconcile_available_at = row.reconcile_lease_until
        await db.commit()
    result = await retrieval.reconcile_turns_detailed(make_chat(), maker, member_id=42, strict=False)
    assert not result.unfinished
    assert (await only_turn(maker)).failure_code == "GENERATION_NOT_ADMITTED"


async def test_event_driven_recovery_fences_through_the_same_rule(monkeypatch, maker):
    from app.services.conversation.event_driven_recovery import recover_due_turns

    await _failed_post_leaves_pending(monkeypatch, maker)

    async def missing(*args, **kwargs):
        return 404, None

    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", missing)
    fence = install(monkeypatch, Fence())
    assert await recover_due_turns(make_chat(), maker) == 1
    assert [call["target_attempt"] for call in fence.calls] == [1]
    turn = await only_turn(maker)
    assert (turn.status, turn.failure_code, turn.generation_attempt) == (
        "failed", "GENERATION_NOT_ADMITTED", 1)
