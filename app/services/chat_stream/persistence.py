from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.errors import Unprocessable
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.services.chat_stream.errors import InternalMemberIdInvalid
from app.services.chat_stream.ledger import (
    AttemptBindingOutcome,
    ChatStreamLedger,
    GenerationIdentityConflict,
)
from app.services.chat_stream.types import (
    TERMINAL_STREAM_EVENTS,
    GenerationExecutionMode,
    NormalizedStreamFrame,
    OpeningSource,
    StreamOperationKind,
    StreamTurnStatus,
)
from app.services.conversation import finalization
from app.services.conversation.last_chatting import advance_last_chatting


class InvalidTerminalEvent(Unprocessable, ValueError):
    """A terminal frame cannot be safely converted into platform history.

    chat-svc 내부 콜백 계약으로 422 `{"outcome": "rejected", "reason"}`.
    """

    code = "INVALID_TERMINAL_EVENT"

    def __init__(self, reason: str) -> None:
        super().__init__(reason, detail={"outcome": "rejected", "reason": reason})


def delivery_member_id(raw: str) -> int:
    """chat-svc 터미널 전달의 `userId`(문자열)를 회원 id 로 읽는다. 아니면 422."""
    try:
        return int(raw)
    except ValueError as exc:
        raise InternalMemberIdInvalid() from exc


class TerminalPersistenceOutcome(Enum):
    NEW = "new"
    REPLAY = "replay"
    REJECTED = "rejected"


@dataclass(frozen=True, slots=True)
class TerminalAttemptPersistenceResult:
    binding: AttemptBindingOutcome
    persistence: TerminalPersistenceOutcome | None


async def persist_terminal(
    session_factory: async_sessionmaker[AsyncSession],
    turn_id: str,
    frame: NormalizedStreamFrame,
    *,
    occurred_at: datetime,
) -> TerminalPersistenceOutcome:
    """Commit one terminal frame, idempotently, for a bound stream turn."""
    _validate_terminal_frame(frame)

    async with session_factory() as db:
        try:
            await _begin_terminal_transaction(db)
            turn = await _locked_turn(db, turn_id)
            outcome = await _persist_terminal_locked(
                db,
                turn=turn,
                frame=frame,
                occurred_at=occurred_at,
            )
            if outcome is TerminalPersistenceOutcome.REJECTED:
                await db.rollback()
            else:
                await db.commit()
            return outcome
        except Exception:
            await db.rollback()
            raise


async def persist_terminal_attempt(
    session_factory: async_sessionmaker[AsyncSession],
    turn_id: str,
    frame: NormalizedStreamFrame,
    *,
    occurred_at: datetime,
    run_id: str | None,
    execution_mode: GenerationExecutionMode,
) -> TerminalAttemptPersistenceResult:
    """Atomically bind, validate, and persist one terminal attempt."""
    _validate_terminal_frame(frame)

    async with session_factory() as db:
        try:
            await _begin_terminal_transaction(db)
            turn = await _locked_turn(db, turn_id)
            binding = await ChatStreamLedger.bind_terminal_attempt(
                db,
                turn=turn,
                event_id=frame.event_id,
                generation_job_id=frame.generation_job_id,
                attempt=frame.attempt,
                execution_mode=execution_mode,
                run_id=run_id,
            )
            if binding is AttemptBindingOutcome.OBSOLETE:
                await db.rollback()
                return TerminalAttemptPersistenceResult(binding, None)

            outcome = await _persist_terminal_locked(
                db,
                turn=turn,
                frame=frame,
                occurred_at=occurred_at,
            )
            if outcome is TerminalPersistenceOutcome.REJECTED:
                await db.rollback()
            else:
                if turn.chat_svc_run_id:
                    await finalization.wake_ready_completion(db, run_id=turn.chat_svc_run_id)
                ready = bool(finalization.ready_completions(db))
                await db.commit()
                from app.services.conversation.finalization_worker import _worker_for
                runner = _worker_for(session_factory)
                # A terminal that leaves no completion ready wakes nobody.
                if runner is not None and ready:
                    runner.wake_completions()
            return TerminalAttemptPersistenceResult(binding, outcome)
        except Exception:
            await db.rollback()
            raise


def _validate_terminal_frame(frame: NormalizedStreamFrame) -> None:
    if (
        frame.event not in TERMINAL_STREAM_EVENTS
        or not frame.terminal
        or frame.event_id is None
        or frame.generation_job_id is None
        or frame.attempt is None
        or frame.data is None
    ):
        raise ValueError("normalized terminal frame required")


async def _persist_terminal_locked(
    db: AsyncSession,
    *,
    turn: ChatStreamTurn,
    frame: NormalizedStreamFrame,
    occurred_at: datetime,
) -> TerminalPersistenceOutcome:
    if (
        turn.status == StreamTurnStatus.PENDING
        and turn.failure_retryable is True
        and frame.attempt == turn.generation_attempt
    ):
        # A retry was admitted after this known failure. A delayed compatibility
        # delivery of the old terminal must not erase the durable pending-retry
        # marker before Chat exposes the next attempt.
        if (
            frame.event == "failed"
            and frame.generation_job_id == turn.generation_job_id
            and frame.event_id == turn.terminal_event_id
        ):
            _validate_terminal_operation(turn, event=frame.event, data=frame.data)
            if (
                _required_failure_code(frame.data) != turn.failure_code
                or _required_retryable(frame.data) is not turn.failure_retryable
            ):
                raise GenerationIdentityConflict(
                    "retry intent failure payload conflicts"
                )
            return TerminalPersistenceOutcome.REPLAY
        raise GenerationIdentityConflict("retry intent terminal identity conflicts")
    if frame.attempt != turn.generation_attempt:
        return TerminalPersistenceOutcome.REJECTED
    if frame.generation_job_id != turn.generation_job_id:
        return TerminalPersistenceOutcome.REJECTED
    if (
        turn.status in (StreamTurnStatus.COMPLETED, StreamTurnStatus.FAILED)
        and frame.event_id != turn.terminal_event_id
    ):
        raise GenerationIdentityConflict("terminal event identity conflicts")

    kind = _validate_terminal_operation(turn, event=frame.event, data=frame.data)

    if frame.event == "failed" and frame.run_event is not None:
        from app.services.character.chat_svc_events import RunEventV1
        from app.services.conversation.run_event_application import (
            ApplyOutcome, apply_run_event, receipt_matches_frame,
        )
        receipt = RunEventV1.parse(dict(frame.run_event))
        data = receipt.to_wire()
        if not receipt_matches_frame(data, frame, run_id=turn.chat_svc_run_id, member_id=turn.member_id):
            raise InvalidTerminalEvent("failure receipt identity conflicts")
        if data.get("committedTurnNo") is not None:
            outcome = await apply_run_event(db, receipt)
            if outcome not in (ApplyOutcome.APPLIED, ApplyOutcome.DUPLICATE):
                return TerminalPersistenceOutcome.REJECTED
            return (TerminalPersistenceOutcome.NEW if outcome == ApplyOutcome.APPLIED
                    else TerminalPersistenceOutcome.REPLAY)
    if frame.event == "failed" and frame.data.get("committedTurnNo") is not None and turn.committed_turn_no is None:
        raise InvalidTerminalEvent("committed failure requires a canonical receipt")

    if frame.event == "failed":
        replay = turn.status == StreamTurnStatus.FAILED
        persisted = await ChatStreamLedger.record_terminal_failure(
            db,
            turn=turn,
            event_id=frame.event_id,
            attempt=frame.attempt,
            code=_required_failure_code(frame.data),
            retryable=_required_retryable(frame.data),
        )
        if not persisted:
            return TerminalPersistenceOutcome.REJECTED
        if replay:
            return TerminalPersistenceOutcome.REPLAY
        return TerminalPersistenceOutcome.NEW

    if turn.status == StreamTurnStatus.COMPLETED:
        if frame.data.get('turnNo') is not None and turn.committed_turn_no not in (None, frame.data['turnNo']):
            raise InvalidTerminalEvent("committed turn identity conflicts")
        if frame.data.get('turnNo') is not None and turn.committed_turn_no is None:
            count = len(_output_texts(frame.data))
            skipped = await _skip_opening_history(db, turn, kind)
            expected = 0 if skipped else count + (kind == StreamOperationKind.MESSAGE)
            history = ChattingHistory
            actual, first, last, bad_time = (await db.execute(select(
                func.count(), func.min(history.chat_segment_index), func.max(history.chat_segment_index),
                func.count().filter((history.chat_segment_index >= 0) & (
                    (history.occurred_at != occurred_at) | history.occurred_at.is_(None))),
            ).where(history.chat_stream_turn_id == turn.id))).one()
            lower = None if skipped else (-1 if kind == StreamOperationKind.MESSAGE else 0)
            upper = None if skipped else count - 1
            if (actual, first, last, bad_time) != (expected, lower, upper, 0):
                raise InvalidTerminalEvent("legacy completed history references conflict")
            turn.committed_turn_no = frame.data['turnNo']
        return TerminalPersistenceOutcome.REPLAY
    if turn.status == StreamTurnStatus.FAILED:
        return TerminalPersistenceOutcome.REJECTED

    room = await _locked_room(db, turn.chatting_room_id)
    if not await _skip_opening_history(db, turn, kind):
        await _insert_output_ready_history(
            db,
            turn=turn,
            room=room,
            kind=kind,
            segment_count=len(_output_texts(frame.data)),
            occurred_at=occurred_at,
        )
    changed = await ChatStreamLedger.mark_terminal(
        db,
        turn=turn,
        event_id=frame.event_id,
        status=StreamTurnStatus.COMPLETED,
        attempt=frame.attempt,
    )
    if not changed:
        raise InvalidTerminalEvent("OUTPUT_READY_TRANSITION_REJECTED")
    if frame.data.get('turnNo') is not None:
        turn.committed_turn_no = frame.data['turnNo']
    if kind is StreamOperationKind.MESSAGE:
        await finalization.request_terminal_check(db, turn=turn, turn_no=frame.data.get("turnNo"))
    return TerminalPersistenceOutcome.NEW


async def _begin_terminal_transaction(db: AsyncSession) -> None:
    # SQLite ignores SELECT FOR UPDATE; take its write lock before reading the turn.
    if db.get_bind().dialect.name == "sqlite":
        await db.execute(text("BEGIN IMMEDIATE"))


async def _locked_turn(db: AsyncSession, turn_id: str) -> ChatStreamTurn:
    hint = await db.get(ChatStreamTurn, turn_id)
    if hint is None:
        raise LookupError(turn_id)
    await finalization.lock_pair(db, hint.member_id, hint.character_id)
    turn = await ChatStreamLedger.lock_terminal(db, turn_id=turn_id)
    if turn is None:
        raise LookupError(turn_id)
    return turn


async def _locked_room(db: AsyncSession, room_id: int) -> ChattingRoom:
    room = await db.scalar(
        select(ChattingRoom).where(ChattingRoom.id == room_id).with_for_update()
    )
    if room is None:
        raise LookupError(room_id)
    return room


def _validate_terminal_operation(
    turn: ChatStreamTurn,
    *,
    event: str,
    data: dict[str, Any] | None,
) -> StreamOperationKind:
    kind = StreamOperationKind(turn.operation_kind)
    turn_no = None if data is None else data.get("turnNo")
    if kind is StreamOperationKind.OPENING:
        if isinstance(turn_no, bool) or turn_no != 0:
            raise InvalidTerminalEvent("OPENING_TURN_NO_INVALID")
    elif turn_no is not None and (
        isinstance(turn_no, bool)
        or not isinstance(turn_no, int)
        or turn_no <= 0
    ):
        raise InvalidTerminalEvent("MESSAGE_TURN_NO_INVALID")

    if event == "output_ready":
        if kind is StreamOperationKind.OPENING:
            try:
                OpeningSource(None if data is None else data.get("source"))
            except ValueError as exc:
                raise InvalidTerminalEvent("OPENING_SOURCE_INVALID") from exc
        elif data is not None and "source" in data:
            raise InvalidTerminalEvent("MESSAGE_SOURCE_FORBIDDEN")
    return kind


async def _skip_opening_history(
    db: AsyncSession,
    turn: ChatStreamTurn,
    kind: StreamOperationKind,
) -> bool:
    if kind is not StreamOperationKind.OPENING or not turn.chat_svc_run_id:
        return False
    existing = await db.scalar(
        select(ChatStreamTurn.id)
        .where(
            ChatStreamTurn.chat_svc_run_id == turn.chat_svc_run_id,
            ChatStreamTurn.operation_kind == StreamOperationKind.MESSAGE.value,
            ChatStreamTurn.status == StreamTurnStatus.COMPLETED.value,
            # Recovery may persist the first greeting after a later message.
            # Suppress only openings admitted after an earlier message, never
            # infer admission order from the order of terminal persistence.
            ChatStreamTurn.created_at < turn.created_at,
        )
        .limit(1)
    )
    return existing is not None


async def _insert_output_ready_history(
    db: AsyncSession,
    *,
    turn: ChatStreamTurn,
    room: ChattingRoom,
    kind: StreamOperationKind,
    segment_count: int,
    occurred_at: datetime,
) -> None:
    if kind is StreamOperationKind.MESSAGE:
        user_history = ChattingHistory(
            chatting_room_id=room.id,
            sender_type="user",
            message_type="text",
            content=None,
            chat_stream_turn_id=turn.id,
            chat_segment_index=-1,
            occurred_at=turn.created_at,
        )
        db.add(user_history)
        await db.flush()

    final_character_row: ChattingHistory | None = None
    for segment_index in range(segment_count):
        final_character_row = ChattingHistory(
            chatting_room_id=room.id,
            sender_type="character",
            message_type="text",
            content=None,
            chat_stream_turn_id=turn.id,
            chat_segment_index=segment_index,
            occurred_at=occurred_at,
        )
        db.add(final_character_row)
        if (segment_index + 1) % 256 == 0:
            await db.flush()
    await db.flush()

    assert final_character_row is not None
    await advance_last_chatting(db, room, final_character_row)


def _output_texts(data: dict[str, Any] | None) -> list[str]:
    if not isinstance(data, dict):
        raise InvalidTerminalEvent("OUTPUT_SEGMENTS_INVALID")
    segments = data.get("segments")
    if not isinstance(segments, list) or not segments:
        raise InvalidTerminalEvent("OUTPUT_SEGMENTS_INVALID")

    texts: list[str] = []
    for segment in segments:
        if not isinstance(segment, dict):
            raise InvalidTerminalEvent("OUTPUT_SEGMENTS_INVALID")
        text = segment.get("text")
        if not isinstance(text, str) or not text.strip():
            raise InvalidTerminalEvent("OUTPUT_SEGMENTS_INVALID")
        texts.append(text)
    return texts


def _required_failure_code(data: dict[str, object]) -> str:
    code = data.get("errorCode")
    if not isinstance(code, str) or not code:
        raise InvalidTerminalEvent("FAILURE_CODE_INVALID")
    return code


def _required_retryable(data: dict[str, object]) -> bool:
    retryable = data.get("retryable")
    if not isinstance(retryable, bool):
        raise InvalidTerminalEvent("FAILURE_RETRYABLE_INVALID")
    return retryable


async def terminal_is_applied(
    db: AsyncSession,
    *,
    turn_id: str,
    frame: NormalizedStreamFrame,
    member_id: int,
    character_id: int,
    run_id: str,
) -> bool:
    """Check the exact committed terminal identity before public delivery.

    A sweep may skip a leased row, retire an absent request, or observe a newer
    attempt. Its aggregate completion boolean cannot authorize this frame.
    """
    _validate_terminal_frame(frame)
    turn = await db.get(ChatStreamTurn, turn_id)
    if turn is None or (
        turn.member_id, turn.character_id, turn.chat_svc_run_id,
        turn.generation_job_id, turn.generation_attempt, turn.terminal_event_id,
    ) != (
        member_id, character_id, run_id,
        frame.generation_job_id, frame.attempt, frame.event_id,
    ):
        return False
    if frame.event == "output_ready":
        return turn.status == StreamTurnStatus.COMPLETED
    return (
        turn.status == StreamTurnStatus.FAILED
        and turn.failure_code == frame.data.get("errorCode")
        and turn.failure_retryable is frame.data.get("retryable")
    )
