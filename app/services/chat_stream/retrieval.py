from __future__ import annotations

import asyncio
from collections.abc import MutableMapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.services.character import chat_svc
from app.services.common.capacity import get_budgets
from app.services.chat_stream.ledger import (
    ChatStreamLedger,
    user_message_fingerprint,
)
from app.services.chat_stream.persistence import persist_terminal_attempt
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    NormalizedStreamFrame,
    StreamTurnStatus,
)

MAX_RECONCILE_TURNS = 32
MAX_LOOKUP_CONCURRENCY = 4
GenerationCache = MutableMapping[str, tuple[int | None, dict | None]]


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


def _unavailable(code: str = "CHAT_HISTORY_UNAVAILABLE") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={"code": code, "retryable": True},
        headers={"Retry-After": "1"},
    )


def _matches_user_message(turn: ChatStreamTurn, value: object) -> bool:
    if turn.operation_kind == "opening":
        return value is None
    if not isinstance(value, str):
        return False
    if turn.user_message_fingerprint is not None:
        return turn.user_message_fingerprint == user_message_fingerprint(value)
    return user_message_fingerprint(turn.user_message) == user_message_fingerprint(value)


async def _read_many(
    turns: Sequence[ChatStreamTurn],
    *,
    cache: GenerationCache,
) -> dict[str, tuple[int | None, dict | None]]:
    semaphore = asyncio.Semaphore(MAX_LOOKUP_CONCURRENCY)

    async def one(turn: ChatStreamTurn):
        cached = cache.get(turn.id)
        if cached is not None or turn.id in cache:
            return turn.id, cached
        assert turn.chat_svc_run_id is not None
        async with semaphore:
            try:
                async with get_budgets().permit(lookup=True):
                    result = await chat_svc.generation_result(
                        turn.member_id, turn.chat_svc_run_id, turn.client_message_id
                    )
            # Adapters and injected transports can fail outside httpx's exception
            # hierarchy. Strictness is applied uniformly by the caller.
            except Exception:  # noqa: BLE001
                result = (None, None)
        cache[turn.id] = result
        return turn.id, result

    pairs = await asyncio.gather(*(one(turn) for turn in turns))
    return {turn_id: result for turn_id, result in pairs if result is not None}


def _terminal_frame(
    turn: ChatStreamTurn, body: dict
) -> tuple[NormalizedStreamFrame, datetime, GenerationExecutionMode] | None:
    if (
        body.get("runId") != turn.chat_svc_run_id
        or body.get("clientMessageId") != turn.client_message_id
        or not _matches_user_message(turn, body.get("userMessage"))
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
        or not isinstance(terminal, dict)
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
        or not isinstance(data, dict)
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


async def reconcile_turns(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    member_id: int | None = None,
    character_id: int | None = None,
    run_id: str | None = None,
    turn_ids: Sequence[str] | None = None,
    strict: bool = True,
    cache: GenerationCache | None = None,
    confirmed_closed: bool = False,
) -> bool:
    """Materialize reference metadata for one bounded sweep of unfinished turns."""
    conditions = [
        ChatStreamTurn.status.in_(
            (StreamTurnStatus.PENDING.value, StreamTurnStatus.STREAMING.value)
        ),
        ChatStreamTurn.chat_svc_run_id.is_not(None),
    ]
    if member_id is not None:
        conditions.append(ChatStreamTurn.member_id == member_id)
    if character_id is not None:
        conditions.append(ChatStreamTurn.character_id == character_id)
    if run_id is not None:
        conditions.append(ChatStreamTurn.chat_svc_run_id == run_id)
    if turn_ids is not None:
        if not turn_ids:
            return True
        conditions.append(ChatStreamTurn.id.in_(tuple(turn_ids)))
    async with session_factory() as db:
        turns = list(
            await db.scalars(
                select(ChatStreamTurn)
                .where(*conditions)
                .order_by(ChatStreamTurn.created_at, ChatStreamTurn.id)
                .limit(MAX_RECONCILE_TURNS + 1)
            )
        )
    truncated = len(turns) > MAX_RECONCILE_TURNS
    turns = turns[:MAX_RECONCILE_TURNS]
    if not turns:
        return True
    request_cache: GenerationCache = cache if cache is not None else {}
    results = await _read_many(turns, cache=request_cache)
    complete = not truncated
    for turn in turns:
        status_code, body = results.get(turn.id, (None, None))
        if status_code == 404:
            if confirmed_closed and await _retire_unadmitted_closed_turn(session_factory, turn):
                continue
            complete = False
            continue
        if status_code == 200 and isinstance(body, dict) and body.get("terminal") is None:
            complete = False
            continue
        if status_code != 200 or not isinstance(body, dict):
            if strict:
                raise _unavailable()
            complete = False
            continue
        try:
            terminal = _terminal_frame(turn, body)
        except ValueError as exc:
            if strict:
                raise _unavailable("CHAT_HISTORY_INVALID_RESULT") from exc
            complete = False
            continue
        if terminal is None:
            complete = False
            continue
        frame, occurred_at, execution_mode = terminal
        if (
            turn.status == StreamTurnStatus.PENDING.value
            and turn.failure_retryable is True
            and frame.attempt <= turn.generation_attempt
        ):
            exact_previous_failure = _is_exact_previous_failure(turn, frame)
            if not exact_previous_failure and strict:
                raise _unavailable("CHAT_HISTORY_INVALID_RESULT")
            # Chat still exposes the exact failure recorded before this retry.
            # Keep the sweep pending through the predispatch race.
            complete = False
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
            if strict:
                raise _unavailable() from exc
            complete = False
            continue
        if result.persistence is None or result.persistence.value == "rejected":
            if strict:
                raise _unavailable("CHAT_HISTORY_INVALID_RESULT")
            complete = False
    if truncated and strict:
        raise _unavailable("CHAT_HISTORY_RECONCILIATION_LIMIT")
    return complete


async def _retire_unadmitted_closed_turn(session_factory, observed):
    """A confirmed closed run + missing remote generation cannot later accept it.

    Preserve admitted attempts and any racing terminal. This is an API admission
    rejection, not an invented Chat terminal or a successful dialogue.
    """
    from app.services.conversation import finalization as f
    async with session_factory() as db:
        await f.lock_pair(db, observed.member_id, observed.character_id)
        turn = await db.scalar(select(ChatStreamTurn).where(ChatStreamTurn.id == observed.id).with_for_update())
        if turn is None or turn.status == "completed":
            return True
        if (turn.status == "pending" and turn.chat_svc_run_id == observed.chat_svc_run_id
            and turn.generation_job_id is None and turn.generation_attempt == 0 and turn.last_event_id == 0):
            turn.status = "failed"
            turn.failure_code = "RUN_CLOSED_BEFORE_ACCEPTED"
            turn.failure_retryable = False
            await db.commit()
            return True
        return turn.status == "failed"


async def cancel_rejected_retry(
    session_factory: async_sessionmaker[AsyncSession], turn_id: str
) -> bool:
    """Restore a failed turn only when Chat still confirms that exact failure."""
    async with session_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        if not (
            turn is not None
            and turn.status == StreamTurnStatus.PENDING.value
            and turn.failure_retryable is True
            and turn.generation_job_id is not None
            and turn.terminal_event_id is not None
        ):
            return False
    result = await _read_many([turn], cache={})
    status_code, body = result.get(turn.id, (None, None))
    if status_code != 200 or not isinstance(body, dict):
        return False
    try:
        terminal = _terminal_frame(turn, body)
    except ValueError:
        return False
    if terminal is None or not _is_exact_previous_failure(turn, terminal[0]):
        return False
    async with session_factory() as db:
        restored = await ChatStreamLedger.cancel_retry_submission(
            db,
            turn_id=turn.id,
            generation_job_id=turn.generation_job_id,
            generation_attempt=turn.generation_attempt,
            terminal_event_id=turn.terminal_event_id,
        )
        await db.commit()
        return restored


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


async def hydrate_history(
    session_factory: async_sessionmaker[AsyncSession],
    rows: Sequence[ChattingHistory],
    *,
    member_id: int,
    cache: GenerationCache | None = None,
) -> list[HistoryMessage]:
    """Return detached response rows; never place Chat dialogue on ORM objects."""
    turn_ids = tuple(
        dict.fromkeys(
            row.chat_stream_turn_id for row in rows if row.chat_stream_turn_id
        )
    )
    if not turn_ids:
        return [_copy(row, content=row.content) for row in rows]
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
    request_cache: GenerationCache = cache if cache is not None else {}
    results = await _read_many(turns, cache=request_cache)
    bodies: dict[str, dict] = {}
    for turn_id in turn_ids:
        turn = by_id[turn_id]
        status_code, body = results.get(turn_id, (None, None))
        if status_code != 200 or not isinstance(body, dict):
            raise _unavailable()
        try:
            terminal_tuple = _terminal_frame(turn, body)
        except ValueError as exc:
            raise _unavailable("CHAT_HISTORY_INVALID_RESULT") from exc
        if terminal_tuple is None:
            raise _unavailable("CHAT_HISTORY_RESULT_PENDING")
        frame, _, execution_mode = terminal_tuple
        if (
            frame.event != "output_ready"
            or turn.status != StreamTurnStatus.COMPLETED.value
            or turn.generation_job_id != frame.generation_job_id
            or turn.generation_attempt != frame.attempt
            or turn.execution_mode != execution_mode.value
            or turn.terminal_event_id != frame.event_id
        ):
            raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID")
        bodies[turn_id] = body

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
            segments = body["terminal"]["data"].get("segments")
            if not isinstance(segments, list) or index >= len(segments):
                raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID")
            segment = segments[index]
            content = segment.get("text") if isinstance(segment, dict) else None
            if not isinstance(content, str) or not content.strip():
                raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID")
        else:
            raise _unavailable("CHAT_HISTORY_REFERENCE_INVALID")
        hydrated.append(_copy(row, content=content))
    return hydrated
