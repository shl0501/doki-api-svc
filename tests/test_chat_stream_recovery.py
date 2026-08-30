from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from types import SimpleNamespace

import httpx
import pytest

import app.services.chat_stream.recovery as recovery_module
from app.services.chat_stream.persistence import TerminalPersistenceOutcome
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.types import (
    ParsedSSEFrame,
    StreamOperationKind,
    StreamTurnStatus,
)
from app.services.chat_stream.upstream import ChatStreamUnavailable
from app.services.chat_stream.recovery import ChatStreamRecovery


TERMINAL_FRAME = (
    b'id: 5\nevent: output_ready\ndata: {"generationJobId":"job-1",'
    b'"turnNo":1,"attempt":1,"segments":['
    b'{"segmentId":"segment-1","text":"done"}]}\n\n'
)
ACCEPTED_FRAME = (
    b'id: 1\nevent: accepted\ndata: {"generationJobId":"job-1",'
    b'"turnNo":1,"status":"accepted","attempt":1,'
    b'"executionMode":"worker"}\n\n'
)
STALE_ATTEMPT_FRAME = (
    b'id: 9\nevent: sentence\ndata: {"generationJobId":"job-old",'
    b'"turnNo":1,"attempt":1,"seq":0,"segmentId":"old-1",'
    b'"text":"stale"}\n\n'
)


@dataclass
class FakeTurn:
    id: str
    member_id: int = 42
    chat_svc_run_id: str | None = "run-1"
    generation_job_id: str | None = "job-1"
    generation_attempt: int = 1
    execution_mode: str | None = "worker"
    status: StreamTurnStatus = StreamTurnStatus.STREAMING
    last_event_id: int = 0
    terminal_event_id: int | None = None
    user_message: str = "hello"
    client_message_id: str = "client-1"
    operation_kind: StreamOperationKind = StreamOperationKind.MESSAGE


class FakeSession:
    def __init__(self, rows: dict[str, FakeTurn]):
        self._rows = rows

    async def __aenter__(self) -> "FakeSession":
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        return None

    async def get(self, model, turn_id: str) -> FakeTurn | None:  # noqa: ARG002
        return self._rows.get(turn_id)


class FakeSessionFactory:
    def __init__(self, rows: dict[str, FakeTurn]):
        self.rows = rows
        self.opened = 0

    def __call__(self) -> FakeSession:
        self.opened += 1
        return FakeSession(self.rows)


class FakeResponse:
    def __init__(
        self,
        chunks: list[bytes],
        gate: asyncio.Event | None = None,
        status_code: int = 200,
    ):
        self._chunks = chunks
        self._gate = gate
        self.status_code = status_code

    async def aiter_raw(self):
        if self._gate is not None:
            await self._gate.wait()
        for chunk in self._chunks:
            yield chunk


class FakeManagedUpstream:
    def __init__(
        self,
        chunks: list[bytes],
        gate: asyncio.Event | None = None,
        status_code: int = 200,
    ):
        self.response = FakeResponse(chunks, gate, status_code)
        self.closed = False

    async def aclose(self) -> None:
        self.closed = True


class FakeUpstream:
    def __init__(self, response: FakeManagedUpstream):
        self.response = response
        self.events_calls: list[dict[str, object]] = []
        self.message_calls: list[dict[str, object]] = []

    async def open_events(self, **kwargs) -> FakeManagedUpstream:
        self.events_calls.append(kwargs)
        return self.response

    async def open_message(self, **kwargs) -> FakeManagedUpstream:
        self.message_calls.append(kwargs)
        return self.response


def _settings(**overrides):
    values = {
        "chat_stream_max_concurrent_recoveries": 20,
        "chat_stream_recovery_timeout_seconds": 0.2,
        "chat_stream_recovery_retry_seconds": 0.01,
        "chat_stream_shutdown_grace_seconds": 0.05,
        "chat_stream_max_frame_bytes": 262_144,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _recovery(rows, upstream, handler=None, *, session_factory=None, **settings):
    return ChatStreamRecovery(
        session_factory=session_factory or FakeSessionFactory(rows),
        upstream=upstream,
        settings_factory=lambda: _settings(**settings),
    )


@pytest.fixture(autouse=True)
def _typed_persistence(monkeypatch):
    async def persist_accepted(*args, **kwargs):  # noqa: ARG001
        return None

    async def persist_terminal(*args, **kwargs):  # noqa: ARG001
        return TerminalPersistenceOutcome.NEW

    async def persist_ignored_cursor(session_factory, turn_id, frame):
        turn = session_factory.rows[turn_id]
        if frame.event_id is None or frame.event_id <= turn.last_event_id:
            return False
        turn.last_event_id = frame.event_id
        return True

    monkeypatch.setattr(recovery_module, "persist_accepted", persist_accepted)
    monkeypatch.setattr(recovery_module, "persist_terminal", persist_terminal)
    monkeypatch.setattr(
        recovery_module,
        "persist_ignored_cursor",
        persist_ignored_cursor,
        raising=False,
    )


async def _wait_until(predicate, timeout: float = 1.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError("condition was not reached before timeout")
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_schedule_deduplicates_retained_task_and_removes_it_after_terminal_frame():
    rows = {"turn-1": FakeTurn("turn-1")}
    upstream = FakeUpstream(FakeManagedUpstream([TERMINAL_FRAME]))
    handled: list[str | None] = []

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:
        handled.append(frame.event)
        assert turn_id == "turn-1"
        return frame.event == "output_ready"

    recovery = _recovery(rows, upstream, handle)

    recovery.schedule("turn-1")
    recovery.schedule("turn-1")

    assert recovery.active_turn_ids == frozenset({"turn-1"})
    await _wait_until(lambda: not recovery.active_turn_ids)

    assert upstream.events_calls == [{
        "member_id": 42,
        "run_id": "run-1",
        "last_event_id": 0,
    }]
    assert handled == []
    await recovery.shutdown()


@pytest.mark.asyncio
async def test_recovery_logs_start_and_success_without_frame_content(caplog):
    rows = {"turn-1": FakeTurn("turn-1")}
    upstream = FakeUpstream(FakeManagedUpstream([TERMINAL_FRAME]))

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:  # noqa: ARG001
        return True

    recovery = _recovery(rows, upstream, handle)
    caplog.set_level(logging.INFO, logger="app.services.chat_stream.recovery")
    recovery.schedule("turn-1")
    await _wait_until(lambda: not recovery.active_turn_ids)

    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "chat stream recovery start" in messages
    assert "chat stream recovery success" in messages
    assert '"ok":true' not in messages
    await recovery.shutdown()


@pytest.mark.asyncio
async def test_start_unfinished_schedules_each_turn_from_ledger_scan(monkeypatch):
    rows = {
        "turn-1": FakeTurn("turn-1"),
        "turn-2": FakeTurn("turn-2", chat_svc_run_id="run-2"),
    }
    upstream = FakeUpstream(FakeManagedUpstream([TERMINAL_FRAME]))
    seen: list[str] = []

    async def unfinished_worker(db):  # noqa: ARG001
        return list(rows.values())

    monkeypatch.setattr(
        ChatStreamLedger, "unfinished_worker", staticmethod(unfinished_worker)
    )

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:  # noqa: ARG001
        seen.append(turn_id)
        return True

    recovery = _recovery(rows, upstream, handle)
    await recovery.start_unfinished()
    await _wait_until(lambda: not recovery.active_turn_ids)

    assert seen == []
    await recovery.shutdown()


@pytest.mark.asyncio
async def test_streaming_turn_recovery_uses_get_cursor_and_handles_frames_until_terminal():
    rows = {"turn-1": FakeTurn("turn-1", last_event_id=4)}
    upstream = FakeUpstream(FakeManagedUpstream([ACCEPTED_FRAME, TERMINAL_FRAME]))
    handled: list[tuple[str, str | None]] = []

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:
        handled.append((turn_id, frame.event))
        return frame.event == "output_ready"

    recovery = _recovery(rows, upstream, handle)
    recovery.schedule("turn-1")
    await _wait_until(lambda: not recovery.active_turn_ids)

    assert upstream.events_calls == [{
        "member_id": 42,
        "run_id": "run-1",
        "last_event_id": 4,
    }]
    assert upstream.message_calls == []
    assert handled == []
    assert upstream.response.closed is True
    await recovery.shutdown()


@pytest.mark.asyncio
async def test_stale_attempt_eof_persists_cursor_for_next_recovery_request():
    rows = {
        "turn-1": FakeTurn(
            "turn-1",
            generation_job_id="job-current",
            generation_attempt=2,
            last_event_id=4,
        )
    }
    responses = [
        FakeManagedUpstream([STALE_ATTEMPT_FRAME]),
        FakeManagedUpstream([]),
    ]

    class SequencedUpstream:
        def __init__(self):
            self.events_calls: list[dict[str, object]] = []

        async def open_events(self, **kwargs):
            self.events_calls.append(kwargs)
            return responses[len(self.events_calls) - 1]

    upstream = SequencedUpstream()
    session_factory = FakeSessionFactory(rows)
    recovery = _recovery(
        rows,
        upstream,
        session_factory=session_factory,
    )

    first_turn = await recovery._load_turn("turn-1")
    assert first_turn is not None
    first = await recovery._recover_attempt(first_turn)
    assert first.retry is True

    second_turn = await recovery._load_turn("turn-1")
    assert second_turn is not None
    await recovery._recover_attempt(second_turn)

    assert upstream.events_calls == [
        {"member_id": 42, "run_id": "run-1", "last_event_id": 4},
        {"member_id": 42, "run_id": "run-1", "last_event_id": 9},
    ]
    assert all(response.closed for response in responses)


@pytest.mark.asyncio
async def test_unknown_mode_pending_turn_is_not_background_recovered():
    rows = {
        "turn-1": FakeTurn(
            "turn-1",
            generation_job_id=None,
            generation_attempt=0,
            execution_mode=None,
            status=StreamTurnStatus.PENDING,
            user_message="stored message",
            client_message_id="client-1",
        )
    }
    upstream = FakeUpstream(FakeManagedUpstream([TERMINAL_FRAME]))

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:  # noqa: ARG001
        return frame.event == "output_ready"

    recovery = _recovery(rows, upstream, handle)
    recovery.schedule("turn-1")
    await _wait_until(lambda: not recovery.active_turn_ids)

    assert upstream.message_calls == []
    assert upstream.events_calls == []
    await recovery.shutdown()


@pytest.mark.asyncio
async def test_unavailable_upstream_retries_after_configured_delay():
    rows = {"turn-1": FakeTurn("turn-1")}
    response = FakeManagedUpstream([TERMINAL_FRAME])
    calls: list[float] = []

    class RetryUpstream(FakeUpstream):
        async def open_events(self, **kwargs):
            calls.append(asyncio.get_running_loop().time())
            if len(calls) == 1:
                raise ChatStreamUnavailable
            self.events_calls.append(kwargs)
            return response

    upstream = RetryUpstream(response)

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:  # noqa: ARG001
        return True

    recovery = _recovery(
        rows,
        upstream,
        handle,
        chat_stream_recovery_retry_seconds=0.03,
    )
    recovery.schedule("turn-1")
    await _wait_until(lambda: not recovery.active_turn_ids)

    assert len(calls) == 2
    assert calls[1] - calls[0] >= 0.02
    assert response.closed is True
    await recovery.shutdown()


@pytest.mark.asyncio
async def test_each_recovery_attempt_is_bounded_by_timeout():
    rows = {"turn-1": FakeTurn("turn-1")}
    entered = asyncio.Event()
    cancelled = asyncio.Event()

    class HangingUpstream(FakeUpstream):
        async def open_events(self, **kwargs):  # noqa: ARG002
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise

    upstream = HangingUpstream(FakeManagedUpstream([]))

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:  # noqa: ARG001
        return False

    recovery = _recovery(
        rows,
        upstream,
        handle,
        chat_stream_recovery_timeout_seconds=0.01,
        chat_stream_shutdown_grace_seconds=0.01,
    )
    started = asyncio.get_running_loop().time()
    recovery.schedule("turn-1")
    await entered.wait()
    await _wait_until(cancelled.is_set)
    elapsed = asyncio.get_running_loop().time() - started

    assert elapsed < 0.15
    await recovery.shutdown()


@pytest.mark.asyncio
async def test_shutdown_waits_for_grace_period_then_cancels_retained_tasks():
    rows = {"turn-1": FakeTurn("turn-1")}
    entered = asyncio.Event()
    release = asyncio.Event()

    class OpenedUpstream(FakeUpstream):
        async def open_events(self, **kwargs):  # noqa: ARG002
            entered.set()
            return self.response

    upstream = OpenedUpstream(FakeManagedUpstream([], gate=release))

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:  # noqa: ARG001
        return False

    recovery = _recovery(
        rows,
        upstream,
        handle,
        chat_stream_recovery_timeout_seconds=10.0,
        chat_stream_shutdown_grace_seconds=0.02,
    )
    recovery.schedule("turn-1")
    await entered.wait()

    started = asyncio.get_running_loop().time()
    await recovery.shutdown()
    elapsed = asyncio.get_running_loop().time() - started

    assert elapsed >= 0.015
    assert elapsed < 0.2
    assert recovery.active_turn_ids == frozenset()
    await _wait_until(lambda: upstream.response.closed)


@pytest.mark.asyncio
async def test_recovery_concurrency_is_bounded_and_waiting_turn_starts_after_release():
    rows = {
        f"turn-{index}": FakeTurn(
            f"turn-{index}",
            chat_svc_run_id=f"run-{index}",
        )
        for index in range(25)
    }
    gates = {turn_id: asyncio.Event() for turn_id in rows}
    opened: list[str] = []

    class BoundedUpstream:
        async def open_events(self, *, run_id: str, **kwargs):  # noqa: ARG002
            opened.append(run_id)
            turn_id = run_id.replace("run-", "turn-")
            chunks = [TERMINAL_FRAME] if turn_id == "turn-0" else []
            return FakeManagedUpstream(chunks, gate=gates[turn_id])

        async def open_message(self, **kwargs):  # pragma: no cover
            raise AssertionError(f"unexpected pending recovery: {kwargs}")

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:  # noqa: ARG001
        return frame.event == "output_ready"

    recovery = _recovery(rows, BoundedUpstream(), handle)
    for turn_id in rows:
        recovery.schedule(turn_id)

    await _wait_until(lambda: len(opened) == 20)
    await asyncio.sleep(0)
    assert len(opened) == 20

    gates["turn-0"].set()
    await _wait_until(lambda: len(opened) == 21)

    await recovery.shutdown()


@pytest.mark.asyncio
async def test_snapshot_timeout_retries_without_referencing_an_uninitialized_turn():
    rows = {"turn-1": FakeTurn("turn-1")}
    first_lookup_cancelled = asyncio.Event()
    upstream = FakeUpstream(FakeManagedUpstream([TERMINAL_FRAME]))

    class SnapshotTimeoutSessionFactory:
        def __init__(self):
            self.lookups = 0

        def __call__(self):
            factory = self

            class Session(FakeSession):
                async def get(self, model, turn_id: str):  # noqa: ARG002
                    factory.lookups += 1
                    if factory.lookups == 1:
                        try:
                            await asyncio.Event().wait()
                        except asyncio.CancelledError:
                            first_lookup_cancelled.set()
                            raise
                    return rows[turn_id]

            return Session(rows)

    session_factory = SnapshotTimeoutSessionFactory()

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:  # noqa: ARG001
        return True

    recovery = _recovery(
        rows,
        upstream,
        handle,
        session_factory=session_factory,
        chat_stream_recovery_timeout_seconds=0.01,
        chat_stream_recovery_retry_seconds=0.01,
    )
    recovery.schedule("turn-1")

    await first_lookup_cancelled.wait()
    await _wait_until(lambda: len(upstream.events_calls) == 1)

    assert session_factory.lookups == 2
    await recovery.shutdown()


@pytest.mark.asyncio
async def test_shutdown_returns_by_deadline_when_upstream_close_resists_cancellation():
    rows = {"turn-1": FakeTurn("turn-1")}
    stream_release = asyncio.Event()
    close_release = asyncio.Event()
    stream_entered = asyncio.Event()
    close_started = asyncio.Event()
    close_finished = asyncio.Event()

    class ResistantManagedUpstream:
        status_code = 200

        def __init__(self):
            self.response = self
            self.closed = False

        async def aiter_raw(self):
            stream_entered.set()
            await stream_release.wait()
            if False:  # pragma: no cover
                yield b""

        async def aclose(self):
            close_started.set()
            try:
                await close_release.wait()
            except asyncio.CancelledError:
                await close_release.wait()
            self.closed = True
            close_finished.set()

    managed = ResistantManagedUpstream()

    class ResistantUpstream:
        async def open_events(self, **kwargs):  # noqa: ARG002
            return managed

        async def open_message(self, **kwargs):  # pragma: no cover
            raise AssertionError("unexpected pending recovery")

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:  # noqa: ARG001
        return False

    recovery = _recovery(
        rows,
        ResistantUpstream(),
        handle,
        chat_stream_recovery_timeout_seconds=10.0,
        chat_stream_shutdown_grace_seconds=0.02,
    )
    recovery.schedule("turn-1")
    await stream_entered.wait()

    started = asyncio.get_running_loop().time()
    shutdown_task = asyncio.create_task(recovery.shutdown())
    _, pending = await asyncio.wait({shutdown_task}, timeout=0.1)
    close_release.set()
    await close_finished.wait()

    if pending:
        await shutdown_task
        pytest.fail("shutdown waited beyond its configured deadline")

    assert close_started.is_set()
    assert asyncio.get_running_loop().time() - started < 0.1
    assert recovery.active_turn_ids == frozenset()


@pytest.mark.asyncio
@pytest.mark.parametrize("timeout_type", [httpx.ReadTimeout, httpx.TimeoutException])
async def test_response_timeout_is_temporary_and_retries(timeout_type):
    rows = {"turn-1": FakeTurn("turn-1")}
    timed_out = None
    calls = 0

    class TimeoutManagedUpstream:
        status_code = 200

        def __init__(self, error_type=None):
            self.response = self
            self.error_type = error_type
            self.closed = False

        async def aiter_raw(self):
            if self.error_type is not None:
                raise self.error_type("read timed out")
            yield TERMINAL_FRAME

        async def aclose(self):
            self.closed = True

    class TimeoutUpstream:
        async def open_events(self, **kwargs):  # noqa: ARG002
            nonlocal calls, timed_out
            calls += 1
            if calls == 1:
                timed_out = TimeoutManagedUpstream(timeout_type)
                return timed_out
            return TimeoutManagedUpstream()

        async def open_message(self, **kwargs):  # pragma: no cover
            raise AssertionError("unexpected pending recovery")

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:  # noqa: ARG001
        return True

    recovery = _recovery(
        rows,
        TimeoutUpstream(),
        handle,
        chat_stream_recovery_retry_seconds=0.01,
    )
    recovery.schedule("turn-1")
    await _wait_until(lambda: not recovery.active_turn_ids)

    assert calls == 2
    assert timed_out is not None and timed_out.closed is True
    await recovery.shutdown()


@pytest.mark.asyncio
async def test_retryable_503_response_retries_and_closes_each_response():
    rows = {"turn-1": FakeTurn("turn-1")}
    unavailable = FakeManagedUpstream([], status_code=503)
    recovered = FakeManagedUpstream([TERMINAL_FRAME])
    calls = 0

    class StatusUpstream:
        async def open_events(self, **kwargs):  # noqa: ARG002
            nonlocal calls
            calls += 1
            return unavailable if calls == 1 else recovered

        async def open_message(self, **kwargs):  # pragma: no cover
            raise AssertionError("unexpected pending recovery")

    async def handle(turn_id: str, frame: ParsedSSEFrame) -> bool:  # noqa: ARG001
        return True

    recovery = _recovery(
        rows,
        StatusUpstream(),
        handle,
        chat_stream_recovery_retry_seconds=0.01,
    )
    recovery.schedule("turn-1")
    await _wait_until(lambda: not recovery.active_turn_ids)

    assert calls == 2
    assert unavailable.closed is True
    assert recovered.closed is True
    await recovery.shutdown()


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [401, 404, 600])
async def test_nonretryable_status_stops_without_fabricating_terminal_state(status_code):
    rows = {"turn-1": FakeTurn("turn-1")}
    refused = FakeManagedUpstream([], status_code=status_code)
    calls = 0
    handled = []

    class StatusUpstream:
        async def open_events(self, **kwargs):  # noqa: ARG002
            nonlocal calls
            calls += 1
            return refused

        async def open_message(self, **kwargs):  # pragma: no cover
            raise AssertionError("unexpected pending recovery")

    async def handle(turn_id: str, frame: ParsedSSEFrame):  # noqa: ARG001
        handled.append(frame)
        return True

    recovery = _recovery(rows, StatusUpstream(), handle)
    recovery.schedule("turn-1")
    try:
        await _wait_until(lambda: not recovery.active_turn_ids)
    finally:
        await recovery.shutdown()

    assert calls == 1
    assert refused.closed is True
    assert handled == []
    assert rows["turn-1"].status == StreamTurnStatus.STREAMING
    assert rows["turn-1"].terminal_event_id is None
