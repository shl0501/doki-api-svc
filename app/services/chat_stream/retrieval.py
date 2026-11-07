from __future__ import annotations

from app.services.character.chat_svc_http import ChatSvcClients
import asyncio
import time
from collections import deque
from collections.abc import Mapping, MutableMapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.services.character.chat_svc_batch import MAX_BATCH_REFERENCES
from app.services.common.retry_after import RETRY_AFTER_SECONDS
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.services.character import chat_svc, chat_svc_recovery
from app.services.character.chat_svc_batch import (
    ChatSvcBatchError,
    GenerationReference,
)
from app.services.chat_stream.errors import ChatStreamRejected
from app.services.chat_stream.ledger import (
    ChatStreamLedger,
    GenerationIdentityConflict,
    user_message_fingerprint,
)
from app.services.chat_stream.persistence import persist_terminal_attempt
from app.services.chat_stream.reconcile_schedule import (
    MAX_RECONCILE_TURNS as MAX_RECONCILE_TURNS,
)
from app.services.chat_stream.reconcile_schedule import (
    SweepResult,
)
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    NormalizedStreamFrame,
    StreamTurnStatus,
)
from app.services.common.capacity import get_budgets

MAX_LOOKUP_CONCURRENCY = 4
GenerationCache = MutableMapping[str, tuple[int | None, dict | None]]


@dataclass(frozen=True, slots=True)
class HistoryReadEvent:
    operation: str
    duration_ms: float
    requests: int
    outcome: str
    reason: str | None


history_read_events: deque[HistoryReadEvent] = deque(maxlen=512)


@dataclass(frozen=True, slots=True)
class HistoryMessage:
    id: int
    chatting_room_id: int
    video_chatting_id: int | None
    content: str | None
    sender_type: str | None
    message_type: str | None
    created_at: datetime
    occurred_at: datetime | None
    chat_stream_turn_id: str | None
    chat_segment_index: int | None


def _unavailable(code: str = "CHAT_HISTORY_UNAVAILABLE") -> ChatStreamRejected:
    return ChatStreamRejected(
        503, code, retryable=True, headers={"Retry-After": RETRY_AFTER_SECONDS}
    )


def _turn_fingerprint(turn: ChatStreamTurn) -> str:
    if turn.user_message_fingerprint is not None:
        return turn.user_message_fingerprint
    return user_message_fingerprint(turn.user_message)


def _matches_user_message(turn: ChatStreamTurn, body: Mapping[str, object]) -> bool:
    value = body.get("userMessage")
    if turn.operation_kind == "opening":
        return value is None
    if not isinstance(value, str):
        return False
    # A job Chat created by fencing knows only the fingerprint, so its
    # userMessage is "". Older Chat bodies carry no fingerprint at all.
    fingerprint = body.get("userMessageFingerprint")
    if fingerprint is not None:
        return fingerprint == _turn_fingerprint(turn)
    return _turn_fingerprint(turn) == user_message_fingerprint(value)


async def _read_many(
    chat: ChatSvcClients,
    turns: Sequence[ChatStreamTurn],
    *,
    cache: GenerationCache,
    deadline: float | None = None,
    metric_operation: str | None = None,
) -> dict[str, tuple[int | None, dict | None]]:
    semaphore = asyncio.Semaphore(MAX_LOOKUP_CONCURRENCY)
    started = time.monotonic()
    request_count = 0

    async def one(turn: ChatStreamTurn):
        nonlocal request_count
        cached = cache.get(turn.id)
        if cached is not None or turn.id in cache:
            return turn.id, cached
        assert turn.chat_svc_run_id is not None
        async with semaphore:
            try:
                if (
                    deadline is not None
                    and asyncio.get_running_loop().time() >= deadline
                ):
                    raise TimeoutError
                async with get_budgets().permit(lookup=True):
                    if (
                        deadline is not None
                        and asyncio.get_running_loop().time() >= deadline
                    ):
                        raise TimeoutError
                    request_count += 1
                    result = await chat_svc.generation_result(
                        chat,
                        turn.member_id, turn.chat_svc_run_id, turn.client_message_id
                    )
            # Adapters and injected transports can fail outside httpx's exception
            # hierarchy. Strictness is applied uniformly by the caller.
            except Exception:  # noqa: BLE001
                result = (None, None)
        cache[turn.id] = result
        return turn.id, result

    try:
        pairs = await asyncio.gather(*(one(turn) for turn in turns))
    except asyncio.CancelledError:
        if metric_operation is not None:
            _record_history_event(
                metric_operation,
                started,
                request_count,
                "cancelled",
                f"history_{metric_operation}_cancelled",
            )
        raise
    except BaseException:
        if metric_operation is not None:
            _record_history_event(
                metric_operation,
                started,
                request_count,
                "error",
                f"history_{metric_operation}_error",
            )
        raise
    if metric_operation is not None:
        _record_history_event(metric_operation, started, request_count, "completed", None)
    return {turn_id: result for turn_id, result in pairs if result is not None}


def _record_history_event(
    operation: str,
    started: float,
    requests: int,
    outcome: str,
    reason: str | None,
) -> None:
    history_read_events.append(
        HistoryReadEvent(
            operation,
            max(0.0, (time.monotonic() - started) * 1000),
            requests,
            outcome,
            reason,
        )
    )


def _terminal_frame(
    turn: ChatStreamTurn, body: Mapping[str, object]
) -> tuple[NormalizedStreamFrame, datetime, GenerationExecutionMode] | None:
    if (
        body.get("runId") != turn.chat_svc_run_id
        or body.get("clientMessageId") != turn.client_message_id
        or not _matches_user_message(turn, body)
    ):
        raise ValueError("generation ownership or request identity conflicts")
    job_id = body.get("generationJobId")
    turn_no = body.get("turnNo")
    attempt = body.get("attempt")
    terminal = body.get("terminal")
    if terminal is None:
        return None
    if (
        not isinstance(job_id, str)
        or not job_id
        or isinstance(turn_no, bool)
        or not isinstance(turn_no, int)
        or turn_no < 0
        or isinstance(attempt, bool)
        or not isinstance(attempt, int)
        or attempt < 1
        or not isinstance(terminal, Mapping)
    ):
        raise ValueError("invalid generation result")
    try:
        execution_mode = GenerationExecutionMode(body.get("executionMode"))
        event_id = terminal["eventId"]
        event_type = terminal["eventType"]
        occurred_at = datetime.fromisoformat(str(terminal["occurredAt"]))
        data = terminal["data"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("invalid terminal result") from exc
    if (
        isinstance(event_id, bool)
        or not isinstance(event_id, int)
        or event_id < 0
        or event_type not in {"output_ready", "failed"}
        or occurred_at.utcoffset() is None
        or not isinstance(data, Mapping)
    ):
        raise ValueError("invalid terminal result")
    expected_status = "ready" if event_type == "output_ready" else "failed"
    if body.get("status") != expected_status:
        raise ValueError("generation status conflicts with terminal event")
    frame_data = {
        "generationJobId": job_id,
        "turnNo": turn_no,
        "attempt": attempt,
        **{
            key: value
            for key, value in data.items()
            if key not in {"generationJobId", "turnNo", "attempt"}
        },
    }
    return (
        NormalizedStreamFrame(
            raw=b"",
            event=event_type,
            event_id=event_id,
            generation_job_id=job_id,
            attempt=attempt,
            data=frame_data,
            terminal=True,
            run_event=data.get("runEvent"),
        ),
        occurred_at.astimezone(UTC),
        execution_mode,
    )


def _is_exact_previous_failure(
    turn: ChatStreamTurn, frame: NormalizedStreamFrame
) -> bool:
    turn_no = frame.data.get("turnNo")
    operation_valid = (
        turn.operation_kind == "opening"
        and not isinstance(turn_no, bool)
        and turn_no == 0
    ) or (
        turn.operation_kind == "message"
        and not isinstance(turn_no, bool)
        and isinstance(turn_no, int)
        and turn_no > 0
    )
    return (
        operation_valid
        and frame.event == "failed"
        and frame.attempt == turn.generation_attempt
        and frame.generation_job_id == turn.generation_job_id
        and frame.event_id == turn.terminal_event_id
        and frame.data.get("errorCode") == turn.failure_code
        and frame.data.get("retryable") is turn.failure_retryable
    )


def _fence_target(turn: ChatStreamTurn) -> int | None:
    """The attempt a pending turn still waits for Chat to acknowledge, if any.

    A first command has no job yet (target 1). A submitted retry keeps its old
    retryable failure until Chat shows the next attempt (target N+1).
    """
    if turn.status != StreamTurnStatus.PENDING.value or turn.committed_turn_no is not None:
        return None
    if turn.generation_attempt == 0 and turn.generation_job_id is None:
        return 1
    if turn.failure_retryable is True and turn.generation_job_id is not None:
        return turn.generation_attempt + 1
    return None


async def _fence(chat: ChatSvcClients, turn: ChatStreamTurn, target_attempt: int) -> tuple[int | None, dict | None]:
    assert turn.chat_svc_run_id is not None
    opening = turn.operation_kind == "opening"
    return await chat_svc_recovery.fence_generation(
        chat,
        turn.member_id,
        turn.chat_svc_run_id,
        turn.client_message_id,
        target_attempt=target_attempt,
        operation_kind="opening" if opening else "message",
        user_message_fingerprint=None if opening else _turn_fingerprint(turn),
    )


def _awaits_unacknowledged_attempt(
    turn: ChatStreamTurn, status_code: int | None, body: object
) -> bool:
    """A finite read proves nothing about the target attempt; only a fence can.

    404 is "no job yet", and a pending retry's exact old failure is "no newer
    attempt yet". Either may still be admitted late, so neither closes a turn.
    """
    target = _fence_target(turn)
    if target is None:
        return False
    if status_code == 404:
        return target == 1
    if target == 1 or status_code != 200 or not isinstance(body, dict):
        return False
    try:
        terminal = _terminal_frame(turn, body)
    except ValueError:
        return False
    return (
        terminal is not None
        and _is_exact_previous_failure(turn, terminal[0])
        and terminal[2].value == turn.execution_mode
    )


async def fence_unaccepted_attempt(
    chat: ChatSvcClients,
    session_factory, *, turn_id: str, target_attempt: int
) -> bool:
    """Settle the attempt one request dispatched but never saw `accepted` for.

    Chat returns that attempt unchanged when it was admitted, or closes it as
    retryable `GENERATION_NOT_ADMITTED`. Either terminal is persisted through
    the ordinary attempt binding. A transport failure leaves the turn pending
    for the sweep, which fences the same target again.
    """
    async with session_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
    if turn is None or turn.chat_svc_run_id is None or _fence_target(turn) != target_attempt:
        return False  # Another owner already moved this turn past the target.
    return await _fence_and_bind(chat, session_factory, turn, target_attempt)


async def fence_if_unacknowledged(chat: ChatSvcClients, session_factory, turn: ChatStreamTurn) -> bool:
    """A recovery owner's check, the same rule the sweep applies inline.

    The caller holds this turn's recovery claim, so no dispatching request is
    sending the target attempt meanwhile (dispatch holds the claim itself).
    """
    status_code, body = (await _read_many(chat, [turn], cache={})).get(turn.id, (None, None))
    if not _awaits_unacknowledged_attempt(turn, status_code, body):
        return False
    return await _fence_and_bind(chat, session_factory, turn, _fence_target(turn))


async def _fence_and_bind(chat: ChatSvcClients, session_factory, turn: ChatStreamTurn, target_attempt: int) -> bool:
    status_code, body = await _fence(chat, turn, target_attempt)
    if status_code != 200 or not isinstance(body, dict):
        return False
    terminal = _terminal_frame(turn, body)
    if terminal is None:
        return False  # Admitted and still generating; its own terminal binds it.
    frame, occurred_at, execution_mode = terminal
    if frame.attempt != target_attempt:
        return False
    result = await persist_terminal_attempt(
        session_factory,
        turn.id,
        frame,
        occurred_at=occurred_at,
        run_id=turn.chat_svc_run_id,
        execution_mode=execution_mode,
    )
    if result.persistence is None or result.persistence.value == "rejected":
        raise ValueError("fenced attempt result is obsolete or conflicts")
    return True


async def refresh_for_dispatch(chat: ChatSvcClients, session_factory, *, turn_id: str) -> None:
    """Read one finite result before repeating a generation command.

    Active or unavailable source state is not permission to start an attempt.
    A pending retry retains its old failure and already-reserved slot. The
    caller reloads under the pair lock before choosing its target attempt.
    """
    from app.services.conversation.finalization_worker import _session

    def bounded_factory():
        return _session(session_factory)

    async with bounded_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        if turn is None or turn.chat_svc_run_id is None:
            raise _unavailable("CHAT_STREAM_UNAVAILABLE")
        if turn.status == "completed" or (
            turn.status == "failed" and (turn.failure_retryable is False or turn.committed_turn_no is not None)
        ):
            return
    status_code, body = (await _read_many(chat, [turn], cache={})).get(turn_id, (None, None))
    if (
        status_code == 404
        and turn.generation_attempt == 0
        and turn.generation_job_id is None
    ):
        return  # Target 1 cannot advance an initial command that arrived late.
    if status_code != 200 or not isinstance(body, dict):
        raise _unavailable("CHAT_STREAM_UNAVAILABLE")
    try:
        terminal = _terminal_frame(turn, body)
        if terminal is None:
            raise ChatStreamRejected(
                409,
                "GENERATION_IN_PROGRESS",
                retryable=True,
                headers={"Retry-After": RETRY_AFTER_SECONDS},
            )
        frame, occurred_at, execution_mode = terminal
        if (
            turn.status == "pending"
            and turn.failure_retryable is True
            and frame.attempt <= turn.generation_attempt
        ):
            if (
                not _is_exact_previous_failure(turn, frame)
                or execution_mode.value != turn.execution_mode
            ):
                raise ValueError("pending retry source identity conflicts")
            return
        result = await persist_terminal_attempt(
            bounded_factory,
            turn_id,
            frame,
            occurred_at=occurred_at,
            run_id=turn.chat_svc_run_id,
            execution_mode=execution_mode,
        )
        if result.persistence is None or result.persistence.value == "rejected":
            raise ValueError("source result is obsolete or conflicts")
    except (ValueError, GenerationIdentityConflict) as exc:
        raise _unavailable("CHAT_HISTORY_INVALID_RESULT") from exc


async def reconcile_turns(chat: ChatSvcClients, session_factory, **kwargs) -> bool:
    """Return completion, including unfinished rows deferred to a later sweep."""
    return not (await reconcile_turns_detailed(chat, session_factory, **kwargs)).unfinished


async def reconcile_turns_detailed(
    chat: ChatSvcClients,
    session_factory: async_sessionmaker[AsyncSession],
    *,
    member_id: int | None = None,
    character_id: int | None = None,
    run_id: str | None = None,
    turn_ids: Sequence[str] | None = None,
    strict: bool = True,
    cache: GenerationCache | None = None,
    confirmed_closed: bool = False,
) -> SweepResult:
    from app.services.chat_stream import reconcile_schedule as schedule
    from app.services.conversation.finalization_worker import _session

    deadline = asyncio.get_running_loop().time() + schedule.execution_seconds()
    try:
        async with asyncio.timeout_at(deadline):
            return await _reconcile_turns_bounded(
                chat,
                lambda: _session(session_factory),
                member_id=member_id,
                character_id=character_id,
                run_id=run_id,
                turn_ids=turn_ids,
                strict=strict,
                cache=cache,
                confirmed_closed=confirmed_closed,
                deadline=deadline,
            )
    except TimeoutError as exc:
        if strict:
            raise _unavailable() from exc
        # No new DB work after timeout. A claim commit may be uncertain if its
        # result never returned; report unfinished and let a fresh sweep inspect.
        # A later unclaimed row may already be due, so the batch lease is not
        # evidence for the earliest due time of the whole requested scope.
        return SweepResult(True, None, 0)


async def _reconcile_turns_bounded(
    chat: ChatSvcClients,
    session_factory,
    *,
    member_id,
    character_id,
    run_id,
    turn_ids,
    strict,
    cache,
    confirmed_closed,
    deadline,
) -> SweepResult:
    from app.services.chat_stream import reconcile_schedule as schedule

    def check_deadline():
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError

    check_deadline()
    filters = schedule.conditions(
        member_id=member_id, character_id=character_id, run_id=run_id, turn_ids=turn_ids
    )
    targeted = turn_ids is not None or confirmed_closed
    turns = await schedule.claim(session_factory, filters, targeted=targeted)
    check_deadline()
    request_cache: GenerationCache = cache if cache is not None else {}
    # Closed-run retirement needs a fresh remote 404, never a cached negative
    # recorded before closure could have won a concurrent dispatch.
    if confirmed_closed:
        for turn in turns:
            request_cache.pop(turn.id, None)
    results = await _read_many(
        chat,
        turns,
        cache=request_cache,
        deadline=deadline,
        metric_operation="reconciliation",
    )
    error = None
    for turn in turns:
        check_deadline()
        status_code, body = results.get(turn.id, (None, None))
        cancelled = False
        try:
            # Closed runs keep their own retirement below; Chat will not fence
            # them. An open run's unacknowledged target is fenced, and the
            # result (admitted or GENERATION_NOT_ADMITTED) binds as any other.
            if not confirmed_closed and _awaits_unacknowledged_attempt(
                turn, status_code, body
            ):
                fenced = await _fence(chat, turn, _fence_target(turn))
                if fenced[0] == 200 and isinstance(fenced[1], dict):
                    status_code, body = fenced
                    request_cache[turn.id] = fenced
            if status_code == 404:
                if confirmed_closed:
                    await _retire_unadmitted_closed_turn(session_factory, turn)
                continue
            if status_code != 200 or not isinstance(body, dict):
                raise _unavailable()
            # Validate ownership even for touched nonterminal results.
            try:
                terminal = _terminal_frame(turn, body)
            except ValueError as exc:
                raise _unavailable("CHAT_HISTORY_INVALID_RESULT") from exc
            if terminal is None:
                continue
            frame, occurred_at, execution_mode = terminal
            if (
                turn.status == StreamTurnStatus.PENDING.value
                and turn.failure_retryable is True
                and frame.attempt <= turn.generation_attempt
            ):
                if not _is_exact_previous_failure(turn, frame):
                    raise _unavailable("CHAT_HISTORY_INVALID_RESULT")
                if execution_mode.value != turn.execution_mode:
                    raise _unavailable("CHAT_HISTORY_INVALID_RESULT")
                if confirmed_closed:
                    await _retire_closed_retry(session_factory, turn, frame)
                continue
            try:
                result = await persist_terminal_attempt(
                    session_factory,
                    turn.id,
                    frame,
                    occurred_at=occurred_at,
                    run_id=turn.chat_svc_run_id,
                    execution_mode=execution_mode,
                )
            except Exception as exc:
                raise _unavailable() from exc
            if result.persistence is None or result.persistence.value == "rejected":
                raise _unavailable("CHAT_HISTORY_INVALID_RESULT")
        except ChatStreamRejected as exc:
            if strict and error is None:
                error = exc
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            # The CAS is a no-op if accepted/retry/terminal progress invalidated
            # this claim. All claimed rows are released even on strict errors.
            if not cancelled and asyncio.get_running_loop().time() < deadline:
                await schedule.defer(session_factory, turn, missing=status_code == 404)
    if error is not None:
        raise error
    # A backlog is not a failed canonical history read. Hydration still validates
    # actual referenced terminal rows and propagates unavailable/corrupt results.
    check_deadline()
    return await schedule.summary(
        session_factory, filters, checked=len(turns), targeted=targeted
    )


async def _retire_closed_retry(session_factory, observed, frame, *, canonical_closed=False):
    """The caller has fresh remote closure proof; fence its exact old failure."""
    from app.models.chatting.chat_run_finalization import ChatRunFinalization
    from app.services.chat_stream import reconcile_schedule as schedule
    from app.services.conversation import finalization as f

    async with session_factory() as db:
        await f.lock_pair(db, observed.member_id, observed.character_id)
        now = await f.database_now(db)
        turn = await db.scalar(
            select(ChatStreamTurn)
            .where(
                *schedule.observed_fence(observed),
                ChatStreamTurn.reconcile_lease_until > now,
            )
            .with_for_update()
        )
        run = await db.get(ChatRunFinalization, observed.chat_svc_run_id)
        if (
            turn is None
            or run is None
            or (turn.member_id, turn.character_id) != (observed.member_id, observed.character_id)
            or turn.execution_mode != observed.execution_mode
            or (run.member_id, run.character_id)
            != (observed.member_id, observed.character_id)
            or not (
                canonical_closed
                or run.force_finalize
                or run.close_without_settlement
                or run.state == "succeeded"
            )
            or not _is_exact_previous_failure(turn, frame)
        ):
            return False
        restored = await ChatStreamLedger.cancel_retry_submission(
            db,
            turn_id=turn.id,
            generation_job_id=turn.generation_job_id,
            generation_attempt=turn.generation_attempt,
            terminal_event_id=turn.terminal_event_id,
        )
        if restored:
            await f.wake_ready_completion(db, run_id=observed.chat_svc_run_id)
        await db.commit()
        return restored


async def _retire_unadmitted_closed_turn(session_factory, observed):
    """A confirmed closed run plus a fresh missing result cannot admit later."""
    from app.services.chat_stream import reconcile_schedule as schedule
    from app.services.conversation import finalization as f

    async with session_factory() as db:
        await f.lock_pair(db, observed.member_id, observed.character_id)
        now = await f.database_now(db)
        turn = await db.scalar(
            select(ChatStreamTurn)
            .where(
                *schedule.observed_fence(observed),
                ChatStreamTurn.reconcile_lease_until > now,
            )
            .with_for_update()
        )
        if (
            turn is not None
            and turn.status == "pending"
            and turn.generation_job_id is None
            and turn.generation_attempt == 0
            and turn.last_event_id == 0
        ):
            turn.status = "failed"
            turn.failure_code = "RUN_CLOSED_BEFORE_ACCEPTED"
            turn.failure_retryable = False
            schedule.invalidate(turn)
            await f.wake_ready_completion(db, run_id=observed.chat_svc_run_id)
            await db.commit()
            return True
        return False


def _copy(row: ChattingHistory, *, content: str | None) -> HistoryMessage:
    return HistoryMessage(
        id=row.id,
        chatting_room_id=row.chatting_room_id,
        video_chatting_id=row.video_chatting_id,
        content=content,
        sender_type=row.sender_type,
        message_type=row.message_type,
        created_at=row.created_at,
        occurred_at=row.occurred_at,
        chat_stream_turn_id=row.chat_stream_turn_id,
        chat_segment_index=row.chat_segment_index,
    )


def _validate_history_bodies(
    turn_ids: tuple[str, ...],
    by_id: Mapping[str, ChatStreamTurn],
    bodies: Mapping[str, Mapping[str, object]],
) -> None:
    for turn_id in turn_ids:
        turn = by_id[turn_id]
        body = bodies[turn_id]
        try:
            terminal_tuple = _terminal_frame(turn, body)
        except ValueError as exc:
            raise _unavailable("CHAT_HISTORY_INVALID_RESULT") from exc
        if terminal_tuple is None:
            raise _unavailable("CHAT_HISTORY_RESULT_PENDING")
        frame, _, execution_mode = terminal_tuple
        ready = frame.event == "output_ready" and turn.status == StreamTurnStatus.COMPLETED.value
        committed_failure = (
            frame.event == "failed" and turn.status == StreamTurnStatus.FAILED.value
            and turn.committed_turn_no is not None
            and type(frame.data.get("committedTurnNo")) is int
            and frame.data["committedTurnNo"] == turn.committed_turn_no == body["turnNo"]
            and frame.data.get("errorCode") == turn.failure_code
            and frame.data.get("retryable") is turn.failure_retryable
        )
        if (
            not (ready or committed_failure)
            or turn.generation_job_id != frame.generation_job_id
            or turn.generation_attempt != frame.attempt
            or turn.execution_mode != execution_mode.value
            or turn.terminal_event_id != frame.event_id
        ):
            raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID")


def _project_history(
    rows: Sequence[ChattingHistory],
    bodies: Mapping[str, Mapping[str, object]],
) -> list[HistoryMessage]:
    hydrated: list[HistoryMessage] = []
    for row in rows:
        if row.chat_stream_turn_id is None:
            hydrated.append(_copy(row, content=row.content))
            continue
        body = bodies[row.chat_stream_turn_id]
        index = row.chat_segment_index
        if index == -1:
            content = body["userMessage"]
        elif isinstance(index, int) and index >= 0:
            terminal = body["terminal"]
            if not isinstance(terminal, Mapping):
                raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID")
            data = terminal.get("data")
            if not isinstance(data, Mapping):
                raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID")
            segments = data.get("segments")
            if (
                not isinstance(segments, Sequence)
                or isinstance(segments, (str, bytes))
                or index >= len(segments)
            ):
                raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID")
            segment = segments[index]
            content = segment.get("text") if isinstance(segment, Mapping) else None
            if not isinstance(content, str) or not content.strip():
                raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID")
        else:
            raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID")
        if not isinstance(content, str):
            raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID")
        hydrated.append(_copy(row, content=content))
    return hydrated


async def _history_turns(
    session_factory: async_sessionmaker[AsyncSession],
    rows: Sequence[ChattingHistory],
    *,
    member_id: int,
) -> tuple[tuple[str, ...], dict[str, ChatStreamTurn]]:
    turn_ids = tuple(
        dict.fromkeys(
            row.chat_stream_turn_id for row in rows if row.chat_stream_turn_id
        )
    )
    if not turn_ids:
        return (), {}
    async with session_factory() as db:
        turns = list(
            await db.scalars(
                select(ChatStreamTurn).where(
                    ChatStreamTurn.id.in_(turn_ids),
                    ChatStreamTurn.member_id == member_id,
                )
            )
        )
    by_id = {turn.id: turn for turn in turns}
    if set(turn_ids) != set(by_id):
        raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID")
    return turn_ids, by_id


async def hydrate_history(
    chat: ChatSvcClients,
    session_factory: async_sessionmaker[AsyncSession],
    rows: Sequence[ChattingHistory],
    *,
    member_id: int,
    cache: GenerationCache | None = None,
) -> list[HistoryMessage]:
    """Return detached response rows; never place Chat dialogue on ORM objects."""
    turn_ids, by_id = await _history_turns(
        session_factory, rows, member_id=member_id
    )
    if not turn_ids:
        return [_copy(row, content=row.content) for row in rows]
    turns = [by_id[turn_id] for turn_id in turn_ids]
    request_cache: GenerationCache = cache if cache is not None else {}
    results = await _read_many(
        chat,
        turns, cache=request_cache, metric_operation="hydration"
    )
    bodies: dict[str, Mapping[str, object]] = {}
    for turn_id in turn_ids:
        status_code, body = results.get(turn_id, (None, None))
        if status_code != 200 or not isinstance(body, dict):
            raise _unavailable()
        bodies[turn_id] = body
    _validate_history_bodies(turn_ids, by_id, bodies)
    return _project_history(rows, bodies)


async def hydrate_history_page(
    chat: ChatSvcClients,
    session_factory: async_sessionmaker[AsyncSession],
    rows: Sequence[ChattingHistory],
    *,
    member_id: int,
) -> list[HistoryMessage]:
    """Hydrate one retained page through exact, sequential canonical batches."""
    turn_ids, by_id = await _history_turns(
        session_factory, rows, member_id=member_id
    )
    if not turn_ids:
        return [_copy(row, content=row.content) for row in rows]
    try:
        references = tuple(
            GenerationReference(
                turn.chat_svc_run_id,
                turn.client_message_id,
                turn.generation_job_id,
                turn.generation_attempt,
                turn.terminal_event_id,
                GenerationExecutionMode(turn.execution_mode),
            )
            for turn in (by_id[turn_id] for turn_id in turn_ids)
        )
    except (TypeError, ValueError) as exc:
        raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID") from exc

    bodies: dict[str, Mapping[str, object]] = {}
    deadline = asyncio.get_running_loop().time() + 5.0
    started = time.monotonic()
    request_count = 0
    try:
        async with asyncio.timeout_at(deadline):
            for offset in range(0, len(references), MAX_BATCH_REFERENCES):
                chunk = references[offset : offset + MAX_BATCH_REFERENCES]
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError
                request_count += 1
                results = await chat_svc.batch_generation_results(
                    chat,
                    chunk,
                    member_id=member_id,
                    timeout=min(3.0, remaining),
                )
                if len(results) != len(chunk):
                    raise ValueError("batch result count changed")
                for expected, result in zip(chunk, results, strict=True):
                    if result.reference != expected:
                        raise ValueError("batch result order or identity changed")
                    bodies[turn_ids[len(bodies)]] = result.body
    except asyncio.CancelledError:
        _record_history_event(
            "hydration",
            started,
            request_count,
            "cancelled",
            "history_hydration_cancelled",
        )
        raise
    except (ChatSvcBatchError, TimeoutError, ValueError) as exc:
        _record_history_event(
            "hydration",
            started,
            request_count,
            "error",
            "history_hydration_error",
        )
        raise _unavailable() from exc

    try:
        _validate_history_bodies(turn_ids, by_id, bodies)
        hydrated = _project_history(rows, bodies)
    except ChatStreamRejected:
        _record_history_event(
            "hydration",
            started,
            request_count,
            "error",
            "history_hydration_invalid",
        )
        raise
    _record_history_event(
        "hydration", started, request_count, "completed", None
    )
    return hydrated
