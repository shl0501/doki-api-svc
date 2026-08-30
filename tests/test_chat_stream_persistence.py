from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import BigInteger, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401 — Base.metadata.create_all 이 모든 테이블을 보게 한다.
import app.services.chat_stream.persistence as persistence_module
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
    ParsedSSEFrame,
    StreamTurnStatus,
)
from app.services.chat_stream.persistence import (
    InvalidTerminalEvent,
    TerminalPersistenceOutcome,
    apply_stream_frame,
    persist_accepted,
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


def _frame(
    event: str,
    event_id: int | None,
    data: dict[str, Any] | None,
) -> ParsedSSEFrame:
    return ParsedSSEFrame(raw=b"", event=event, event_id=event_id, data=data)


async def _history(maker, room_id: int) -> list[ChattingHistory]:
    async with maker() as db:
        return list(
            await db.scalars(
                select(ChattingHistory)
                .where(ChattingHistory.chatting_room_id == room_id)
                .order_by(ChattingHistory.id)
            )
        )


async def test_accepted_advances_cursor_without_history_and_idless_draft_is_ignored(maker):
    turn_id, room_id = await _seed_turn(maker)

    assert (
        await apply_stream_frame(
            maker,
            turn_id,
            _frame("accepted", 1, {"generationJobId": "g-1"}),
        )
        is False
    )

    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        assert turn.status == StreamTurnStatus.STREAMING
        assert turn.generation_job_id == "g-1"
        assert turn.last_event_id == 1
    assert await _history(maker, room_id) == []

    class NoDatabaseAccess:
        def __call__(self):
            raise AssertionError("id-less draft must not open a database session")

    assert (
        await apply_stream_frame(
            NoDatabaseAccess(),
            turn_id,
            _frame("draft_delta", None, {"text": "초안"}),
        )
        is False
    )


async def test_attempt_accepted_and_terminal_persist_metadata_and_history_once(maker):
    turn_id, room_id = await _seed_turn(maker, user_message="attempt user")
    accepted = NormalizedStreamFrame(
        raw=b"accepted",
        event="accepted",
        event_id=1,
        generation_job_id="job-attempt-1",
        attempt=1,
        data={
            "generationJobId": "job-attempt-1",
            "turnNo": 1,
            "attempt": 1,
            "status": "accepted",
            "executionMode": "worker",
        },
    )
    terminal = NormalizedStreamFrame(
        raw=b"terminal",
        event="output_ready",
        event_id=7,
        generation_job_id="job-attempt-1",
        attempt=1,
        data={
            "generationJobId": "job-attempt-1",
            "turnNo": 1,
            "attempt": 1,
            "segments": [{"segmentId": "segment-1", "text": "attempt reply"}],
        },
        terminal=True,
    )

    await persist_accepted(maker, turn_id, accepted)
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
    accepted = NormalizedStreamFrame(
        raw=b"accepted",
        event="accepted",
        event_id=1,
        generation_job_id="job-current",
        attempt=1,
        data={
            "generationJobId": "job-current",
            "turnNo": 1,
            "attempt": 1,
            "status": "accepted",
            "executionMode": "worker",
        },
    )
    stale_terminal = NormalizedStreamFrame(
        raw=b"stale",
        event="output_ready",
        event_id=2,
        generation_job_id="job-stale",
        attempt=0,
        data={
            "generationJobId": "job-stale",
            "turnNo": 1,
            "attempt": 0,
            "segments": [{"segmentId": "segment-1", "text": "stale reply"}],
        },
        terminal=True,
    )

    await persist_accepted(maker, turn_id, accepted)

    assert (
        await persist_terminal(maker, turn_id, stale_terminal)
        is TerminalPersistenceOutcome.REJECTED
    )
    assert await _history(maker, room_id) == []


async def test_ignored_stale_attempt_cursor_advances_monotonically_without_other_changes(
    maker,
):
    turn_id, room_id = await _seed_turn(maker)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        turn.generation_job_id = "job-current"
        turn.generation_attempt = 2
        turn.execution_mode = GenerationExecutionMode.WORKER.value
        turn.status = StreamTurnStatus.STREAMING
        turn.last_event_id = 4
        await db.commit()

    stale = NormalizedStreamFrame(
        raw=b"",
        event="sentence",
        event_id=9,
        generation_job_id="job-old",
        attempt=1,
        data=None,
        ignored=True,
    )
    assert await persistence_module.persist_ignored_cursor(maker, turn_id, stale) is True

    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        first_updated_at = turn.updated_at
        assert turn.last_event_id == 9
        assert turn.generation_job_id == "job-current"
        assert turn.generation_attempt == 2
        assert turn.status == StreamTurnStatus.STREAMING
        assert turn.terminal_event_id is None

    assert await persistence_module.persist_ignored_cursor(maker, turn_id, stale) is False
    older = NormalizedStreamFrame(
        raw=b"",
        event="sentence",
        event_id=8,
        generation_job_id="job-old",
        attempt=1,
        data=None,
        ignored=True,
    )
    assert await persistence_module.persist_ignored_cursor(maker, turn_id, older) is False

    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        assert turn.last_event_id == 9
        assert turn.updated_at == first_updated_at
    assert await _history(maker, room_id) == []

async def test_events_from_another_generation_job_are_ignored(maker):
    turn_id, room_id = await _seed_turn(maker)
    await apply_stream_frame(maker, turn_id, _frame("accepted", 1, {"generationJobId": "g-1"}))

    wrong_sentence = _frame(
        "sentence", 2, {"generationJobId": "g-2", "text": "wrong job"}
    )
    wrong_terminal = _frame(
        "output_ready",
        3,
        {
            "generationJobId": "g-2",
            "segments": [{"text": "wrong terminal"}],
        },
    )

    assert await apply_stream_frame(maker, turn_id, wrong_sentence) is False
    assert await apply_stream_frame(maker, turn_id, wrong_terminal) is False

    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        rows = list(
            await db.scalars(
                select(ChattingHistory).where(
                    ChattingHistory.chatting_room_id == room_id
                )
            )
        )

    assert turn is not None
    assert turn.status == StreamTurnStatus.STREAMING
    assert turn.generation_job_id == "g-1"
    assert turn.last_event_id == 1
    assert rows == []


async def test_output_ready_persists_user_and_ordered_character_history_once(maker):
    turn_id, room_id = await _seed_turn(maker, user_message="오늘 어땠어요?")
    await apply_stream_frame(maker, turn_id, _frame("accepted", 1, {"generationJobId": "g-1"}))
    terminal = _frame(
        "output_ready",
        8,
        {
            "generationJobId": "g-1",
            "segments": [
                {"segmentId": "s1", "text": "반가워요."},
                {"segmentId": "s2", "text": "오늘 어땠어요?"},
            ],
        },
    )

    assert await apply_stream_frame(maker, turn_id, terminal) is True

    async with maker() as db:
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
        assert [(row.sender_type, row.message_type, row.content) for row in rows] == [
            ("user", "text", "오늘 어땠어요?"),
            ("character", "text", "반가워요."),
            ("character", "text", "오늘 어땠어요?"),
        ]
        assert room.last_chatting_id == rows[-1].id
        assert turn.status == StreamTurnStatus.COMPLETED
        assert turn.last_event_id == 8
        assert turn.terminal_event_id == 8

    assert await apply_stream_frame(maker, turn_id, terminal) is True
    assert len(await _history(maker, room_id)) == 3


async def test_failed_marks_turn_failed_without_history(maker):
    turn_id, room_id = await _seed_turn(maker)
    await apply_stream_frame(maker, turn_id, _frame("accepted", 1, {"generationJobId": "g-1"}))

    assert await apply_stream_frame(
        maker,
        turn_id,
        _frame("failed", 9, {"generationJobId": "g-1", "code": "E_UPSTREAM"}),
    ) is True

    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        assert turn.status == StreamTurnStatus.FAILED
        assert turn.last_event_id == 9
        assert turn.terminal_event_id == 9
    assert await _history(maker, room_id) == []


async def test_replayed_failed_terminal_is_still_reported_as_durable(maker):
    turn_id, room_id = await _seed_turn(maker)
    accepted = _frame("accepted", 1, {"generationJobId": "g-1"})
    failed = _frame(
        "failed", 9, {"generationJobId": "g-1", "code": "E_UPSTREAM"}
    )

    await apply_stream_frame(maker, turn_id, accepted)
    assert await apply_stream_frame(maker, turn_id, failed) is True
    assert await apply_stream_frame(maker, turn_id, failed) is True
    assert await _history(maker, room_id) == []


@pytest.mark.parametrize(
    ("data", "payload_marker"),
    [
        ({}, "missing-segments"),
        ({"segments": []}, "empty-segments"),
        ({"segments": {}}, "non-list-segments"),
        ({"segments": [{"segmentId": "s1", "text": "   "}]}, "blank-text"),
        ({"segments": [{"segmentId": "s1"}]}, "missing-text"),
    ],
)
async def test_malformed_output_ready_fails_turn_without_history(
    maker,
    data: dict[str, Any],
    payload_marker: str,
):
    turn_id, room_id = await _seed_turn(maker)
    await apply_stream_frame(maker, turn_id, _frame("accepted", 1, {"generationJobId": "g-1"}))
    data = {"generationJobId": "g-1", **data}

    with pytest.raises(InvalidTerminalEvent) as raised:
        await apply_stream_frame(maker, turn_id, _frame("output_ready", 10, data))

    assert str(raised.value) == "OUTPUT_SEGMENTS_INVALID"
    assert payload_marker not in str(raised.value)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        assert turn.status == StreamTurnStatus.FAILED
        assert turn.last_event_id == 10
        assert turn.terminal_event_id == 10
    assert await _history(maker, room_id) == []


async def test_terminal_without_event_id_fails_turn_without_persisting_payload(maker):
    turn_id, room_id = await _seed_turn(maker)
    await apply_stream_frame(maker, turn_id, _frame("accepted", 1, {"generationJobId": "g-1"}))
    data = {"generationJobId": "g-1", "segments": [{"text": "secret payload"}]}

    with pytest.raises(InvalidTerminalEvent, match="TERMINAL_EVENT_ID_REQUIRED"):
        await apply_stream_frame(maker, turn_id, _frame("output_ready", None, data))

    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        assert turn.status == StreamTurnStatus.FAILED
        assert turn.last_event_id == 1
    assert await _history(maker, room_id) == []


async def test_history_insert_failure_rolls_back_partial_flush_and_terminal_state(maker):
    turn_id, room_id = await _seed_turn(maker)
    await apply_stream_frame(maker, turn_id, _frame("accepted", 1, {"generationJobId": "g-1"}))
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
    terminal = _frame(
        "output_ready",
        8,
        {
            "generationJobId": "g-1",
            "segments": [{"segmentId": "s1", "text": "반가워요."}],
        },
    )

    with pytest.raises(RuntimeError, match="forced character history insert failure"):
        await apply_stream_frame(failing_maker, turn_id, terminal)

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
        assert (
            list(
                await db.scalars(
                    select(ChattingHistory).where(
                        ChattingHistory.chatting_room_id == room_id
                    )
                )
            )
            == []
        )


async def test_concurrent_duplicate_output_ready_persists_history_once(tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'terminal-race.db'}",
        connect_args={"timeout": 2.0},
    )
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    seed_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    turn_id, room_id = await _seed_turn(seed_maker)
    await apply_stream_frame(
        seed_maker, turn_id, _frame("accepted", 1, {"generationJobId": "g-1"})
    )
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
    terminal = _frame(
        "output_ready",
        8,
        {
            "generationJobId": "g-1",
            "segments": [
                {"segmentId": "s1", "text": "반가워요."},
                {"segmentId": "s2", "text": "오늘 어땠어요?"},
            ]
        },
    )

    try:
        results = await asyncio.gather(
            apply_stream_frame(concurrent_maker, turn_id, terminal),
            apply_stream_frame(concurrent_maker, turn_id, terminal),
        )

        assert results == [True, True]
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
