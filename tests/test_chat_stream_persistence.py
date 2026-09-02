from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import BigInteger, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401 — Base.metadata.create_all 이 모든 테이블을 보게 한다.
from app.db.base import Base
from app.models.character.character import Character
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.models.media.voice import Voice
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    NormalizedStreamFrame,
    StreamTurnStatus,
)
from app.services.chat_stream.persistence import (
    InvalidTerminalEvent,
    TerminalPersistenceOutcome,
    persist_terminal,
)


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(type_, compiler, **kw):  # noqa: ARG001
    # SQLite는 INTEGER PRIMARY KEY 만 자동증가한다. BIGINT 로 렌더하면 id 가 NULL 이 된다.
    return "INTEGER"


@pytest.fixture
async def maker():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield session_factory
    await engine.dispose()


async def _seed_turn(
    maker: async_sessionmaker[AsyncSession],
    *,
    user_message: str = "안녕",
) -> tuple[str, int]:
    async with maker() as db:
        member = Member(nickname="owner")
        voice = Voice(description="owner voice")
        character = Character(name="캐릭터", handle="character-owner", voice=voice)
        member_character = MemberCharacter(member=member, character=character)
        room = ChattingRoom(
            member=member,
            character=character,
            member_character=member_character,
        )
        db.add(room)
        await db.flush()
        result = await ChatStreamLedger.admit(
            db,
            member_id=member.id,
            character_id=character.id,
            chatting_room_id=room.id,
            client_message_id="client-1",
            user_message=user_message,
        )
        await db.commit()
        return result.turn.id, room.id


async def _bind_attempt(
    maker: async_sessionmaker[AsyncSession],
    turn_id: str,
    *,
    generation_job_id: str = "job-1",
    attempt: int = 1,
    event_id: int = 1,
) -> None:
    """내부 터미널 엔드포인트가 하듯 턴에 (job, attempt) 정체성을 묶는다."""
    async with maker() as db:
        await ChatStreamLedger.record_accepted(
            db,
            turn_id=turn_id,
            event_id=event_id,
            generation_job_id=generation_job_id,
            attempt=attempt,
            execution_mode=GenerationExecutionMode.WORKER,
        )
        await db.commit()


def _terminal(
    event: str,
    event_id: int,
    data: dict[str, Any],
    *,
    generation_job_id: str = "job-1",
    attempt: int = 1,
) -> NormalizedStreamFrame:
    return NormalizedStreamFrame(
        raw=b"terminal",
        event=event,
        event_id=event_id,
        generation_job_id=generation_job_id,
        attempt=attempt,
        data={"generationJobId": generation_job_id, "attempt": attempt, **data},
        terminal=True,
    )


async def _history(maker, room_id: int) -> list[ChattingHistory]:
    async with maker() as db:
        return list(
            await db.scalars(
                select(ChattingHistory)
                .where(ChattingHistory.chatting_room_id == room_id)
                .order_by(ChattingHistory.id)
            )
        )


async def test_terminal_persists_metadata_and_history_once(maker):
    turn_id, room_id = await _seed_turn(maker, user_message="attempt user")
    await _bind_attempt(maker, turn_id, generation_job_id="job-attempt-1")
    terminal = _terminal(
        "output_ready",
        7,
        {"turnNo": 1, "segments": [{"segmentId": "segment-1", "text": "attempt reply"}]},
        generation_job_id="job-attempt-1",
    )

    assert (
        await persist_terminal(maker, turn_id, terminal)
        is TerminalPersistenceOutcome.NEW
    )
    assert (
        await persist_terminal(maker, turn_id, terminal)
        is TerminalPersistenceOutcome.REPLAY
    )

    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        assert turn.generation_job_id == "job-attempt-1"
        assert turn.generation_attempt == 1
        assert turn.execution_mode == GenerationExecutionMode.WORKER.value
        assert turn.status == StreamTurnStatus.COMPLETED
        assert turn.last_event_id == 7
        assert turn.terminal_event_id == 7
    assert [
        (row.sender_type, row.content) for row in await _history(maker, room_id)
    ] == [("user", "attempt user"), ("character", "attempt reply")]


async def test_stale_terminal_attempt_is_rejected(maker):
    turn_id, room_id = await _seed_turn(maker)
    await _bind_attempt(maker, turn_id, generation_job_id="job-current")
    stale_terminal = _terminal(
        "output_ready",
        2,
        {"turnNo": 1, "segments": [{"segmentId": "segment-1", "text": "stale reply"}]},
        generation_job_id="job-stale",
        attempt=0,
    )

    assert (
        await persist_terminal(maker, turn_id, stale_terminal)
        is TerminalPersistenceOutcome.REJECTED
    )
    assert await _history(maker, room_id) == []


async def test_terminal_from_another_generation_job_is_rejected(maker):
    turn_id, room_id = await _seed_turn(maker)
    await _bind_attempt(maker, turn_id, generation_job_id="g-1")
    wrong_terminal = _terminal(
        "output_ready",
        9,
        {"segments": [{"segmentId": "s1", "text": "다른 잡"}]},
        generation_job_id="g-2",
    )

    assert (
        await persist_terminal(maker, turn_id, wrong_terminal)
        is TerminalPersistenceOutcome.REJECTED
    )
    assert await _history(maker, room_id) == []
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        assert turn.status == StreamTurnStatus.STREAMING
        assert turn.generation_job_id == "g-1"


async def test_failed_marks_turn_failed_without_history_and_replays(maker):
    turn_id, room_id = await _seed_turn(maker)
    await _bind_attempt(maker, turn_id)
    failed = _terminal(
        "failed",
        4,
        {"errorCode": "GENERATION_FAILED", "retryable": True},
    )

    assert (
        await persist_terminal(maker, turn_id, failed)
        is TerminalPersistenceOutcome.NEW
    )
    assert (
        await persist_terminal(maker, turn_id, failed)
        is TerminalPersistenceOutcome.REPLAY
    )

    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        assert turn.status == StreamTurnStatus.FAILED
        assert turn.failure_code == "GENERATION_FAILED"
        assert turn.failure_retryable is True
        assert turn.terminal_event_id == 4
    assert await _history(maker, room_id) == []


async def test_output_ready_after_failed_is_rejected(maker):
    turn_id, room_id = await _seed_turn(maker)
    await _bind_attempt(maker, turn_id)
    failed = _terminal("failed", 4, {"errorCode": "X", "retryable": False})
    late = _terminal("output_ready", 5, {"segments": [{"segmentId": "s1", "text": "늦음"}]})

    assert await persist_terminal(maker, turn_id, failed) is TerminalPersistenceOutcome.NEW
    assert (
        await persist_terminal(maker, turn_id, late)
        is TerminalPersistenceOutcome.REJECTED
    )
    assert await _history(maker, room_id) == []


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"segments": []},
        {"segments": [{"segmentId": "s1"}]},
        {"segments": [{"segmentId": "s1", "text": "   "}]},
        {"segments": ["not-a-dict"]},
    ],
)
async def test_malformed_output_ready_raises_without_touching_turn(maker, data):
    turn_id, room_id = await _seed_turn(maker)
    await _bind_attempt(maker, turn_id)

    with pytest.raises(InvalidTerminalEvent, match="OUTPUT_SEGMENTS_INVALID"):
        await persist_terminal(maker, turn_id, _terminal("output_ready", 10, data))

    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        # 잘못된 페이로드는 저장하지 않고 호출자(내부 엔드포인트)가 422 로 돌려준다.
        # 턴은 그대로 두어 chat-svc 재전송이나 운영 조치가 가능해야 한다.
        assert turn.status == StreamTurnStatus.STREAMING
        assert turn.terminal_event_id is None
    assert await _history(maker, room_id) == []


async def test_history_insert_failure_rolls_back_partial_flush_and_terminal_state(maker):
    turn_id, room_id = await _seed_turn(maker)
    await _bind_attempt(maker, turn_id, generation_job_id="g-1")
    flush_calls: list[int] = []

    class FailAfterUserHistoryFlush(AsyncSession):
        async def flush(self, *args, **kwargs):
            flush_calls.append(len(flush_calls) + 1)
            if len(flush_calls) == 2:
                raise RuntimeError("forced character history insert failure")
            return await super().flush(*args, **kwargs)

    failing_maker = async_sessionmaker(
        maker.kw["bind"],
        class_=FailAfterUserHistoryFlush,
        expire_on_commit=False,
    )
    terminal = _terminal(
        "output_ready",
        8,
        {"segments": [{"segmentId": "s1", "text": "반가워요."}]},
        generation_job_id="g-1",
    )

    with pytest.raises(RuntimeError, match="forced character history insert failure"):
        await persist_terminal(failing_maker, turn_id, terminal)

    assert flush_calls == [1, 2]
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        room = await db.get(ChattingRoom, room_id)
        assert turn is not None
        assert room is not None
        assert turn.status == StreamTurnStatus.STREAMING
        assert turn.last_event_id == 1
        assert turn.terminal_event_id is None
        assert room.last_chatting_id is None
    assert await _history(maker, room_id) == []


async def test_concurrent_duplicate_output_ready_persists_history_once(tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'terminal-race.db'}",
        connect_args={"timeout": 2.0},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    seed_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    turn_id, room_id = await _seed_turn(seed_maker)
    await _bind_attempt(seed_maker, turn_id, generation_job_id="g-1")
    second_reader = asyncio.Event()
    reader_count = 0

    class CoordinatedSession(AsyncSession):
        async def scalar(self, statement, *args, **kwargs):
            nonlocal reader_count
            result = await super().scalar(statement, *args, **kwargs)
            reader_count += 1
            if reader_count == 2:
                second_reader.set()
            elif reader_count == 1:
                try:
                    await asyncio.wait_for(second_reader.wait(), timeout=0.1)
                except TimeoutError:
                    pass
            return result

    concurrent_maker = async_sessionmaker(
        engine,
        class_=CoordinatedSession,
        expire_on_commit=False,
    )
    terminal = _terminal(
        "output_ready",
        8,
        {
            "segments": [
                {"segmentId": "s1", "text": "반가워요."},
                {"segmentId": "s2", "text": "오늘 어땠어요?"},
            ]
        },
        generation_job_id="g-1",
    )

    try:
        results = await asyncio.gather(
            persist_terminal(concurrent_maker, turn_id, terminal),
            persist_terminal(concurrent_maker, turn_id, terminal),
        )

        assert sorted(r.value for r in results) == ["new", "replay"]
        async with seed_maker() as db:
            rows = list(
                await db.scalars(
                    select(ChattingHistory)
                    .where(ChattingHistory.chatting_room_id == room_id)
                    .order_by(ChattingHistory.id)
                )
            )
            room = await db.get(ChattingRoom, room_id)
            turn = await db.get(ChatStreamTurn, turn_id)
            assert room is not None
            assert turn is not None
            assert [
                (row.sender_type, row.content) for row in rows
            ] == [
                ("user", "안녕"),
                ("character", "반가워요."),
                ("character", "오늘 어땠어요?"),
            ]
            assert room.last_chatting_id == rows[-1].id
            assert turn.status == StreamTurnStatus.COMPLETED
            assert turn.last_event_id == 8
            assert turn.terminal_event_id == 8
    finally:
        await engine.dispose()

