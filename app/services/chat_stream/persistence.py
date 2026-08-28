from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.sse import frame_generation_job_id
from app.services.chat_stream.types import (
    TERMINAL_STREAM_EVENTS,
    ParsedSSEFrame,
    StreamTurnStatus,
)


class InvalidTerminalEvent(ValueError):
    """A terminal frame cannot be safely converted into platform history."""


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

    try:
        texts = _output_texts(frame.data)
    except InvalidTerminalEvent:
        await ChatStreamLedger.mark_terminal(
            db,
            turn=turn,
            event_id=_required_event_id(frame),
            status=StreamTurnStatus.FAILED,
        )
        await db.commit()
        raise

    room = await db.get(ChattingRoom, turn.chatting_room_id)
    if room is None:
        raise LookupError(turn.chatting_room_id)

    user_row = ChattingHistory(
        chatting_room_id=room.id,
        sender_type="user",
        message_type="text",
        content=turn.user_message,
    )
    db.add(user_row)
    await db.flush()

    final_character_row: ChattingHistory | None = None
    for text in texts:
        final_character_row = ChattingHistory(
            chatting_room_id=room.id,
            sender_type="character",
            message_type="text",
            content=text,
        )
        db.add(final_character_row)
        await db.flush()

    assert final_character_row is not None
    room.last_chatting_id = final_character_row.id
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
    turn.updated_at = datetime.now(timezone.utc)
    await db.flush()


async def _locked_turn(db: AsyncSession, turn_id: str) -> ChatStreamTurn:
    turn = await ChatStreamLedger.lock_terminal(db, turn_id=turn_id)
    if turn is None:
        raise LookupError(turn_id)
    return turn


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
