from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.sse import frame_generation_job_id
from app.services.chat_stream.types import (
    TERMINAL_STREAM_EVENTS,
    GenerationExecutionMode,
    NormalizedStreamFrame,
    OpeningSource,
    ParsedSSEFrame,
    StreamOperationKind,
    StreamTurnStatus,
)


class InvalidTerminalEvent(ValueError):
    """A terminal frame cannot be safely converted into platform history."""


class TerminalPersistenceOutcome(Enum):
    NEW = "new"
    REPLAY = "replay"
    REJECTED = "rejected"


async def persist_accepted(
    session_factory: async_sessionmaker[AsyncSession],
    turn_id: str,
    frame: NormalizedStreamFrame,
) -> None:
    if (
        frame.event != "accepted"
        or frame.event_id is None
        or frame.generation_job_id is None
        or frame.attempt is None
        or frame.data is None
    ):
        raise ValueError("normalized accepted frame required")
    try:
        execution_mode = GenerationExecutionMode(str(frame.data["executionMode"]))
    except (KeyError, ValueError) as exc:
        raise ValueError("accepted execution mode required") from exc

    async with session_factory() as db:
        try:
            await ChatStreamLedger.record_accepted(
                db,
                turn_id=turn_id,
                event_id=frame.event_id,
                generation_job_id=frame.generation_job_id,
                attempt=frame.attempt,
                execution_mode=execution_mode,
            )
            await db.commit()
        except Exception:
            await db.rollback()
            raise


async def persist_ignored_cursor(
    session_factory: async_sessionmaker[AsyncSession],
    turn_id: str,
    frame: NormalizedStreamFrame,
) -> bool:
    if (
        not frame.ignored
        or frame.event_id is None
        or frame.generation_job_id is None
        or frame.attempt is None
        or frame.attempt <= 0
    ):
        return False

    async with session_factory() as db:
        try:
            await _begin_terminal_transaction(db)
            turn = await _locked_turn(db, turn_id)
            if (
                frame.attempt >= turn.generation_attempt
                or frame.event_id <= turn.last_event_id
            ):
                await db.rollback()
                return False
            turn.last_event_id = frame.event_id
            turn.updated_at = datetime.now(timezone.utc)
            await db.commit()
            return True
        except Exception:
            await db.rollback()
            raise


async def persist_terminal(
    session_factory: async_sessionmaker[AsyncSession],
    turn_id: str,
    frame: NormalizedStreamFrame,
) -> TerminalPersistenceOutcome:
    if (
        frame.event not in TERMINAL_STREAM_EVENTS
        or not frame.terminal
        or frame.event_id is None
        or frame.generation_job_id is None
        or frame.attempt is None
        or frame.data is None
    ):
        raise ValueError("normalized terminal frame required")

    async with session_factory() as db:
        try:
            await _begin_terminal_transaction(db)
            turn = await _locked_turn(db, turn_id)
            if frame.attempt != turn.generation_attempt:
                await db.rollback()
                return TerminalPersistenceOutcome.REJECTED
            if frame.generation_job_id != turn.generation_job_id:
                await db.rollback()
                return TerminalPersistenceOutcome.REJECTED

            kind = _validate_terminal_operation(
                turn, event=frame.event, data=frame.data
            )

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
                await db.commit()
                if not persisted:
                    return TerminalPersistenceOutcome.REJECTED
                if replay:
                    return TerminalPersistenceOutcome.REPLAY
                return TerminalPersistenceOutcome.NEW

            if turn.status == StreamTurnStatus.COMPLETED:
                await db.commit()
                return TerminalPersistenceOutcome.REPLAY
            if turn.status == StreamTurnStatus.FAILED:
                await db.rollback()
                return TerminalPersistenceOutcome.REJECTED

            room = await _locked_room(db, turn.chatting_room_id)
            if not await _skip_opening_history(db, turn, kind):
                await _insert_output_ready_history(
                    db,
                    turn=turn,
                    room=room,
                    kind=kind,
                    texts=_output_texts(frame.data),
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
            await db.commit()
            return TerminalPersistenceOutcome.NEW
        except Exception:
            await db.rollback()
            raise


async def apply_stream_frame(
    session_factory: async_sessionmaker[AsyncSession],
    turn_id: str,
    frame: ParsedSSEFrame,
) -> bool:
    """Apply one parsed upstream frame to the durable turn ledger.

    Nonterminal frames without a durable event ID are ephemeral and are deliberately
    ignored. Terminal frames are committed in the same transaction as their ledger
    and history changes so a retry cannot create a partial turn.
    """
    if not frame.event_id_valid:
        return False
    if frame.event_id is None and frame.event not in TERMINAL_STREAM_EVENTS:
        return False
    if frame.data is None or frame_generation_job_id(frame) is None:
        return False

    async with session_factory() as db:
        try:
            if frame.event in TERMINAL_STREAM_EVENTS:
                await _begin_terminal_transaction(db)
            turn = await _locked_turn(db, turn_id)
            frame_job_id = frame_generation_job_id(frame)
            if turn.generation_job_id is None:
                if frame.event != "accepted":
                    return False
            elif turn.generation_job_id != frame_job_id:
                return False
            if frame.event_id is None:
                await _mark_invalid_terminal(db, turn_id=turn_id)
                await db.commit()
                raise InvalidTerminalEvent("TERMINAL_EVENT_ID_REQUIRED")
            if frame.event == "output_ready":
                return await _persist_output_ready(db, turn_id=turn_id, frame=frame)
            if frame.event == "failed":
                return await _persist_failed(db, turn=turn, frame=frame)

            generation_job_id = (
                str(frame.data["generationJobId"])
                if frame.event == "accepted"
                and frame.data is not None
                and "generationJobId" in frame.data
                else None
            )
            await ChatStreamLedger.advance(
                db,
                turn_id=turn_id,
                event_id=frame.event_id,
                generation_job_id=generation_job_id,
            )
            await db.commit()
            return False
        except Exception:
            await db.rollback()
            raise


async def _begin_terminal_transaction(db: AsyncSession) -> None:
    # SQLite ignores SELECT FOR UPDATE; take its write lock before reading the turn.
    if db.get_bind().dialect.name == "sqlite":
        await db.execute(text("BEGIN IMMEDIATE"))


async def _persist_output_ready(
    db: AsyncSession,
    *,
    turn_id: str,
    frame: ParsedSSEFrame,
) -> bool:
    turn = await _locked_turn(db, turn_id)
    if _is_terminal(turn):
        await ChatStreamLedger.mark_terminal(
            db,
            turn=turn,
            event_id=_required_event_id(frame),
            status=StreamTurnStatus.COMPLETED,
        )
        await db.commit()
        return True

    kind = _validate_terminal_operation(
        turn, event="output_ready", data=frame.data
    )
    room = await _locked_room(db, turn.chatting_room_id)
    if await _skip_opening_history(db, turn, kind):
        await ChatStreamLedger.mark_terminal(
            db,
            turn=turn,
            event_id=_required_event_id(frame),
            status=StreamTurnStatus.COMPLETED,
        )
        await db.commit()
        return True

    try:
        texts = _output_texts(frame.data)
    except InvalidTerminalEvent:
        turn.failure_code = "OUTPUT_SEGMENTS_INVALID"
        turn.failure_retryable = False
        await ChatStreamLedger.mark_terminal(
            db,
            turn=turn,
            event_id=_required_event_id(frame),
            status=StreamTurnStatus.FAILED,
        )
        await db.commit()
        raise

    await _insert_output_ready_history(
        db, turn=turn, room=room, kind=kind, texts=texts
    )
    await ChatStreamLedger.mark_terminal(
        db,
        turn=turn,
        event_id=_required_event_id(frame),
        status=StreamTurnStatus.COMPLETED,
    )
    await db.commit()
    return True


async def _persist_failed(
    db: AsyncSession,
    *,
    turn: ChatStreamTurn,
    frame: ParsedSSEFrame,
) -> bool:
    if turn.failure_code is None:
        code = (
            None
            if frame.data is None
            else frame.data.get("errorCode", frame.data.get("code"))
        )
        turn.failure_code = str(code or "LEGACY_STREAM_FAILED")[:64]
        retryable = None if frame.data is None else frame.data.get("retryable")
        turn.failure_retryable = retryable if isinstance(retryable, bool) else False
    await ChatStreamLedger.mark_terminal(
        db,
        turn=turn,
        event_id=_required_event_id(frame),
        status=StreamTurnStatus.FAILED,
    )
    await db.commit()
    return True


async def _mark_invalid_terminal(db: AsyncSession, *, turn_id: str) -> None:
    turn = await _locked_turn(db, turn_id)
    if _is_terminal(turn):
        return
    turn.status = StreamTurnStatus.FAILED
    turn.failure_code = "TERMINAL_EVENT_ID_REQUIRED"
    turn.failure_retryable = False
    turn.updated_at = datetime.now(timezone.utc)
    await db.flush()


async def _locked_turn(db: AsyncSession, turn_id: str) -> ChatStreamTurn:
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
    texts: list[str],
) -> None:
    if kind is StreamOperationKind.MESSAGE:
        db.add(
            ChattingHistory(
                chatting_room_id=room.id,
                sender_type="user",
                message_type="text",
                content=turn.user_message,
            )
        )
        await db.flush()

    final_character_row: ChattingHistory | None = None
    for output_text in texts:
        final_character_row = ChattingHistory(
            chatting_room_id=room.id,
            sender_type="character",
            message_type="text",
            content=output_text,
        )
        db.add(final_character_row)
        await db.flush()

    assert final_character_row is not None
    room.last_chatting_id = final_character_row.id


def _is_terminal(turn: ChatStreamTurn) -> bool:
    return turn.status in (StreamTurnStatus.COMPLETED, StreamTurnStatus.FAILED)


def _required_event_id(frame: ParsedSSEFrame) -> int:
    if frame.event_id is None:
        raise InvalidTerminalEvent("TERMINAL_EVENT_ID_REQUIRED")
    return frame.event_id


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
