from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import HTTPException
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
from app.services.chat_stream.ledger import ChatStreamLedger, GenerationIdentityConflict
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    NormalizedStreamFrame,
    StreamTurnStatus,
)
from app.services.chat_stream.persistence import (
    InvalidTerminalEvent,
    TerminalPersistenceOutcome,
    persist_terminal,
    persist_terminal_attempt,
)
from app.services.chat_stream.retrieval import hydrate_history, reconcile_turns
from app.services.character import chat_svc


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


async def _admit_turn_in_room(
    maker: async_sessionmaker[AsyncSession],
    room_id: int,
    *,
    client_message_id: str,
    created_at: datetime,
) -> str:
    async with maker() as db:
        room = await db.get(ChattingRoom, room_id)
        assert room is not None
        result = await ChatStreamLedger.admit(
            db,
            member_id=room.member_id,
            character_id=room.character_id,
            chatting_room_id=room.id,
            client_message_id=client_message_id,
            user_message=client_message_id,
        )
        result.turn.created_at = created_at
        await db.commit()
        return result.turn.id


async def _set_turn_created_at(
    maker: async_sessionmaker[AsyncSession], turn_id: str, created_at: datetime
) -> None:
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        turn.created_at = created_at
        await db.commit()


async def _persist(
    maker: async_sessionmaker[AsyncSession],
    turn_id: str,
    frame: NormalizedStreamFrame,
    *,
    occurred_at: datetime = datetime(2026, 9, 4, 9, 30, tzinfo=UTC),
) -> TerminalPersistenceOutcome:
    return await persist_terminal(
        maker,
        turn_id,
        frame,
        occurred_at=occurred_at,
    )


async def test_terminal_persists_metadata_and_history_once(maker):
    turn_id, room_id = await _seed_turn(maker, user_message="attempt user")
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.chat_svc_run_id = "run-1"
        await db.commit()
    await _bind_attempt(maker, turn_id, generation_job_id="job-attempt-1")
    terminal = _terminal(
        "output_ready",
        7,
        {"turnNo": 1, "segments": [{"segmentId": "segment-1", "text": "attempt reply"}]},
        generation_job_id="job-attempt-1",
    )

    assert (
        await _persist(maker, turn_id, terminal)
        is TerminalPersistenceOutcome.NEW
    )
    assert (
        await _persist(maker, turn_id, terminal)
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
        assert turn.user_message == ""
    rows = await _history(maker, room_id)
    assert [(row.sender_type, row.content) for row in rows] == [
        ("user", None),
        ("character", None),
    ]
    assert [row.chat_stream_turn_id for row in rows] == [turn_id, turn_id]
    assert [row.chat_segment_index for row in rows] == [-1, 0]


async def test_reference_history_is_hydrated_without_mutating_stored_content(
    maker, monkeypatch
):
    turn_id, room_id = await _seed_turn(maker, user_message="attempt user")
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.chat_svc_run_id = "run-1"
        await db.commit()
    await _bind_attempt(maker, turn_id, generation_job_id="job-attempt-1")
    terminal = _terminal(
        "output_ready",
        7,
        {"turnNo": 1, "segments": [{"segmentId": "s-1", "text": "reply"}]},
        generation_job_id="job-attempt-1",
    )
    await _persist(maker, turn_id, terminal)

    async def lookup(member_id, run_id, client_message_id):
        return 200, {
            "runId": run_id,
            "clientMessageId": client_message_id,
            "generationJobId": "job-attempt-1",
            "turnNo": 1,
            "attempt": 1,
            "executionMode": "worker",
            "status": "ready",
            "userMessage": "attempt user",
            "terminal": {
                "eventId": 7,
                "eventType": "output_ready",
                "occurredAt": "2026-09-04T09:30:00Z",
                "data": {"turnNo": 1, "segments": [{"segmentId": "s-1", "text": "reply"}]},
            },
        }

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    rows = await _history(maker, room_id)
    hydrated = await hydrate_history(maker, rows, member_id=1)
    assert [row.content for row in hydrated] == ["attempt user", "reply"]
    assert [row.content for row in await _history(maker, room_id)] == [None, None]


async def test_reference_history_accepts_chat_canonical_whitespace(maker, monkeypatch):
    turn_id, room_id = await _seed_turn(
        maker, user_message="hello\n\twide   world"
    )
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.chat_svc_run_id = "run-whitespace"
        await db.commit()
    await _bind_attempt(maker, turn_id, generation_job_id="job-whitespace")
    await _persist(
        maker,
        turn_id,
        _terminal(
            "output_ready",
            7,
            {"turnNo": 1, "segments": [{"segmentId": "s-1", "text": "reply"}]},
            generation_job_id="job-whitespace",
        ),
    )

    async def lookup(member_id, run_id, client_message_id):  # noqa: ARG001
        return 200, {
            "runId": "run-whitespace",
            "clientMessageId": "client-1",
            "generationJobId": "job-whitespace",
            "turnNo": 1,
            "attempt": 1,
            "executionMode": "worker",
            "status": "ready",
            "userMessage": "hello wide world",
            "terminal": {
                "eventId": 7,
                "eventType": "output_ready",
                "occurredAt": "2026-09-04T09:30:00Z",
                "data": {
                    "turnNo": 1,
                    "segments": [{"segmentId": "s-1", "text": "reply"}],
                },
            },
        }

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    hydrated = await hydrate_history(
        maker, await _history(maker, room_id), member_id=1
    )
    assert [row.content for row in hydrated] == ["hello wide world", "reply"]


async def test_legacy_unfinished_body_accepts_chat_canonical_whitespace(
    maker, monkeypatch
):
    turn_id, room_id = await _seed_turn(
        maker, user_message="hello\n\twide   world"
    )
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.user_message = "hello\n\twide   world"
        turn.user_message_fingerprint = None
        turn.chat_svc_run_id = "run-legacy"
        await db.commit()

    async def lookup(member_id, run_id, client_message_id):  # noqa: ARG001
        return 200, {
            "runId": "run-legacy",
            "clientMessageId": "client-1",
            "generationJobId": "job-legacy",
            "turnNo": 1,
            "attempt": 1,
            "executionMode": "inline",
            "status": "ready",
            "userMessage": "hello wide world",
            "terminal": {
                "eventId": 2,
                "eventType": "output_ready",
                "occurredAt": "2026-09-04T09:30:00Z",
                "data": {
                    "turnNo": 1,
                    "segments": [{"segmentId": "s-1", "text": "legacy reply"}],
                },
            },
        }

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    assert await reconcile_turns(maker, turn_ids=[turn_id]) is True
    rows = await _history(maker, room_id)
    hydrated = await hydrate_history(maker, rows, member_id=1)
    assert [row.content for row in hydrated] == [
        "hello wide world",
        "legacy reply",
    ]


async def test_reconcile_turns_materializes_terminal_references(maker, monkeypatch):
    turn_id, room_id = await _seed_turn(maker, user_message="attempt user")
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.chat_svc_run_id = "run-1"
        await db.commit()

    async def lookup(member_id, run_id, client_message_id):
        return 200, {
            "runId": "run-1",
            "clientMessageId": client_message_id,
            "generationJobId": "job-1",
            "turnNo": 1,
            "attempt": 1,
            "executionMode": "inline",
            "status": "ready",
            "userMessage": "attempt user",
            "terminal": {
                "eventId": 2,
                "eventType": "output_ready",
                "occurredAt": "2026-09-04T09:30:00Z",
                "data": {"turnNo": 1, "segments": [{"segmentId": "s-1", "text": "reply"}]},
            },
        }

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    assert await reconcile_turns(maker, turn_ids=[turn_id]) is True
    assert [row.chat_segment_index for row in await _history(maker, room_id)] == [-1, 0]


async def test_reconcile_waits_past_old_failure_for_durably_submitted_retry(
    maker, monkeypatch
):
    turn_id, room_id = await _seed_turn(maker, user_message="retry me")
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.chat_svc_run_id = "run-retry"
        await db.commit()
    await _bind_attempt(maker, turn_id, generation_job_id="job-1")
    await _persist(
        maker,
        turn_id,
        _terminal(
            "failed",
            2,
            {"turnNo": 1, "errorCode": "TEMP", "retryable": True},
            generation_job_id="job-1",
        ),
    )
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert await ChatStreamLedger.mark_retry_submitted(db, turn=turn) is True
        await db.commit()

    source = {
        "runId": "run-retry",
        "clientMessageId": "client-1",
        "generationJobId": "job-1",
        "turnNo": 1,
        "attempt": 1,
        "executionMode": "worker",
        "status": "failed",
        "userMessage": "retry me",
        "terminal": {
            "eventId": 2,
            "eventType": "failed",
            "occurredAt": "2026-09-04T09:30:00Z",
            "data": {
                "turnNo": 1,
                "errorCode": "TEMP",
                "retryable": True,
            },
        },
    }

    async def lookup(member_id, run_id, client_message_id):  # noqa: ARG001
        return 200, source

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    assert await reconcile_turns(maker, turn_ids=[turn_id]) is False
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == StreamTurnStatus.PENDING
        assert turn.generation_attempt == 1

    source.update(
        generationJobId="job-2",
        attempt=2,
        status="ready",
        terminal={
            "eventId": 4,
            "eventType": "output_ready",
            "occurredAt": "2026-09-04T09:31:00Z",
            "data": {
                "turnNo": 1,
                "segments": [{"segmentId": "s-2", "text": "recovered"}],
            },
        },
    )
    assert await reconcile_turns(maker, turn_ids=[turn_id]) is True
    assert [row.chat_segment_index for row in await _history(maker, room_id)] == [-1, 0]
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == StreamTurnStatus.COMPLETED
        assert turn.generation_attempt == 2


async def _pending_retry_with_old_failure(maker):
    turn_id, _ = await _seed_turn(maker, user_message="retry me")
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.chat_svc_run_id = "run-retry"
        await db.commit()
    await _bind_attempt(maker, turn_id, generation_job_id="job-1")
    old_failure = _terminal(
        "failed",
        2,
        {"turnNo": 1, "errorCode": "TEMP", "retryable": True},
        generation_job_id="job-1",
    )
    await _persist(maker, turn_id, old_failure)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert await ChatStreamLedger.mark_retry_submitted(db, turn=turn) is True
        await db.commit()
    return turn_id, old_failure


async def test_old_terminal_replay_cannot_erase_pending_retry_intent(maker):
    turn_id, old_failure = await _pending_retry_with_old_failure(maker)

    replay = await persist_terminal_attempt(
        maker,
        turn_id,
        old_failure,
        occurred_at=datetime(2026, 9, 4, 9, 30, tzinfo=UTC),
        run_id="run-retry",
        execution_mode=GenerationExecutionMode.WORKER,
    )

    assert replay.persistence is TerminalPersistenceOutcome.REPLAY
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == StreamTurnStatus.PENDING
        assert turn.generation_attempt == 1
        assert turn.failure_retryable is True


async def test_pending_retry_rejects_changed_old_failure_payload(maker):
    turn_id, _ = await _pending_retry_with_old_failure(maker)
    conflicting_failure = _terminal(
        "failed",
        2,
        {"turnNo": 1, "errorCode": "DIFFERENT", "retryable": True},
        generation_job_id="job-1",
    )

    with pytest.raises(GenerationIdentityConflict, match="payload conflicts"):
        await persist_terminal_attempt(
            maker,
            turn_id,
            conflicting_failure,
            occurred_at=datetime(2026, 9, 4, 9, 30, tzinfo=UTC),
            run_id="run-retry",
            execution_mode=GenerationExecutionMode.WORKER,
        )
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == StreamTurnStatus.PENDING


async def test_pending_retry_rejects_malformed_old_failure_operation(maker):
    turn_id, _ = await _pending_retry_with_old_failure(maker)
    malformed_failure = _terminal(
        "failed",
        2,
        {"turnNo": 0, "errorCode": "TEMP", "retryable": True},
        generation_job_id="job-1",
    )

    with pytest.raises(InvalidTerminalEvent, match="MESSAGE_TURN_NO_INVALID"):
        await persist_terminal_attempt(
            maker,
            turn_id,
            malformed_failure,
            occurred_at=datetime(2026, 9, 4, 9, 30, tzinfo=UTC),
            run_id="run-retry",
            execution_mode=GenerationExecutionMode.WORKER,
        )


async def test_pending_retry_rejects_old_attempt_output_ready(maker):
    turn_id, _ = await _pending_retry_with_old_failure(maker)
    conflicting_success = _terminal(
        "output_ready",
        2,
        {"turnNo": 1, "segments": [{"segmentId": "s-1", "text": "wrong"}]},
        generation_job_id="job-1",
    )

    with pytest.raises(GenerationIdentityConflict, match="terminal identity conflicts"):
        await persist_terminal_attempt(
            maker,
            turn_id,
            conflicting_success,
            occurred_at=datetime(2026, 9, 4, 9, 30, tzinfo=UTC),
            run_id="run-retry",
            execution_mode=GenerationExecutionMode.WORKER,
        )
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == StreamTurnStatus.PENDING


async def test_opening_reconcile_accepts_null_source_user_message(maker, monkeypatch):
    turn_id, room_id = await _seed_turn(maker, user_message="")
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.operation_kind = "opening"
        turn.chat_svc_run_id = "run-opening"
        await db.commit()

    async def lookup(member_id, run_id, client_message_id):  # noqa: ARG001
        return 200, {
            "runId": "run-opening",
            "clientMessageId": "client-1",
            "generationJobId": "job-opening",
            "turnNo": 0,
            "attempt": 1,
            "executionMode": "inline",
            "status": "ready",
            "userMessage": None,
            "terminal": {
                "eventId": 1,
                "eventType": "output_ready",
                "occurredAt": "2026-09-04T09:30:00Z",
                "data": {
                    "turnNo": 0,
                    "source": "generated",
                    "segments": [{"segmentId": "s-0", "text": "opening"}],
                },
            },
        }

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    assert await reconcile_turns(maker, turn_ids=[turn_id]) is True
    rows = await _history(maker, room_id)
    assert [(row.sender_type, row.content, row.chat_segment_index) for row in rows] == [
        ("character", None, 0)
    ]
    assert [row.content for row in await hydrate_history(maker, rows, member_id=1)] == [
        "opening"
    ]


async def test_strict_reconcile_surfaces_backlog_beyond_bounded_sweep(
    maker, monkeypatch
):
    turn_id, _ = await _seed_turn(maker, user_message="pending")
    async with maker() as db:
        first = await db.get(ChatStreamTurn, turn_id)
        first.chat_svc_run_id = "run-0"
        for index in range(1, 33):
            db.add(
                ChatStreamTurn(
                    id=f"turn-{index:02d}",
                    member_id=first.member_id,
                    character_id=first.character_id,
                    chatting_room_id=first.chatting_room_id,
                    client_message_id=f"client-{index:02d}",
                    user_message="pending",
                    operation_kind="message",
                    chat_svc_run_id=f"run-{index}",
                    status="pending",
                )
            )
        await db.commit()

    calls = 0

    async def lookup(member_id, run_id, client_message_id):  # noqa: ARG001
        nonlocal calls
        calls += 1
        return 200, {
            "runId": run_id,
            "clientMessageId": client_message_id,
            "generationJobId": f"job-{run_id}",
            "turnNo": 1,
            "attempt": 1,
            "executionMode": "worker",
            "status": "generating",
            "userMessage": "pending",
            "terminal": None,
        }

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    with pytest.raises(HTTPException) as exc_info:
        await reconcile_turns(maker, member_id=1, strict=True)
    assert exc_info.value.status_code == 503
    assert exc_info.value.detail["code"] == "CHAT_HISTORY_RECONCILIATION_LIMIT"
    assert calls == 32


async def test_missing_bound_generation_remains_incomplete_for_all_sweeps(
    maker, monkeypatch
):
    turn_id, _ = await _seed_turn(maker)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.chat_svc_run_id = "missing-run"
        await db.commit()

    async def missing(member_id, run_id, client_message_id):  # noqa: ARG001
        return 404, None

    monkeypatch.setattr(chat_svc, "generation_result", missing)
    assert await reconcile_turns(maker, turn_ids=[turn_id], strict=False) is False
    assert await reconcile_turns(maker, turn_ids=[turn_id], strict=True) is False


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
        await _persist(maker, turn_id, stale_terminal)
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
        await _persist(maker, turn_id, wrong_terminal)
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
        await _persist(maker, turn_id, failed)
        is TerminalPersistenceOutcome.NEW
    )
    assert (
        await _persist(maker, turn_id, failed)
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


async def test_output_ready_after_failed_with_different_event_id_conflicts(maker):
    turn_id, room_id = await _seed_turn(maker)
    await _bind_attempt(maker, turn_id)
    failed = _terminal("failed", 4, {"errorCode": "X", "retryable": False})
    late = _terminal("output_ready", 5, {"segments": [{"segmentId": "s1", "text": "늦음"}]})

    assert await _persist(maker, turn_id, failed) is TerminalPersistenceOutcome.NEW
    with pytest.raises(GenerationIdentityConflict, match="terminal event identity"):
        await _persist(maker, turn_id, late)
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
        await _persist(maker, turn_id, _terminal("output_ready", 10, data))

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
        await _persist(failing_maker, turn_id, terminal)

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
            _persist(concurrent_maker, turn_id, terminal),
            _persist(concurrent_maker, turn_id, terminal),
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
                (row.sender_type, row.content, row.chat_segment_index)
                for row in rows
            ] == [
                ("user", None, -1),
                ("character", None, 0),
                ("character", None, 1),
            ]
            assert {row.chat_stream_turn_id for row in rows} == {turn_id}
            assert room.last_chatting_id == rows[-1].id
            assert turn.status == StreamTurnStatus.COMPLETED
            assert turn.last_event_id == 8
            assert turn.terminal_event_id == 8
    finally:
        await engine.dispose()


async def test_output_ready_uses_turn_time_for_user_and_event_time_for_character(maker):
    turn_time = datetime(2026, 9, 4, 9, 0, tzinfo=UTC)
    event_time = datetime(2026, 9, 4, 9, 30, tzinfo=UTC)
    turn_id, room_id = await _seed_turn(maker)
    await _set_turn_created_at(maker, turn_id, turn_time)
    await _bind_attempt(maker, turn_id)

    outcome = await _persist(
        maker,
        turn_id,
        _terminal(
            "output_ready",
            7,
            {"turnNo": 1, "segments": [{"segmentId": "s1", "text": "답장"}]},
        ),
        occurred_at=event_time,
    )

    assert outcome is TerminalPersistenceOutcome.NEW
    histories = await _history(maker, room_id)
    assert histories[0].occurred_at is not None
    assert histories[1].occurred_at is not None
    assert histories[0].occurred_at.replace(tzinfo=UTC) == turn_time
    assert histories[1].occurred_at.replace(tzinfo=UTC) == event_time


async def test_late_old_projection_does_not_rewind_last_chatting_id(maker):
    t1_time = datetime(2026, 9, 4, 9, 0, tzinfo=UTC)
    t2_time = datetime(2026, 9, 4, 10, 0, tzinfo=UTC)
    t1_id, room_id = await _seed_turn(maker, user_message="t1")
    await _set_turn_created_at(maker, t1_id, t1_time)
    t2_id = await _admit_turn_in_room(
        maker,
        room_id,
        client_message_id="client-2",
        created_at=t2_time,
    )
    await _bind_attempt(maker, t1_id, generation_job_id="job-1")
    await _bind_attempt(maker, t2_id, generation_job_id="job-2")

    await _persist(
        maker,
        t2_id,
        _terminal(
            "output_ready",
            8,
            {"turnNo": 2, "segments": [{"segmentId": "s2", "text": "t2 reply"}]},
            generation_job_id="job-2",
        ),
        occurred_at=t2_time,
    )
    t2_character = (await _history(maker, room_id))[-1]

    await _persist(
        maker,
        t1_id,
        _terminal(
            "output_ready",
            7,
            {"turnNo": 1, "segments": [{"segmentId": "s1", "text": "t1 reply"}]},
            generation_job_id="job-1",
        ),
        occurred_at=t1_time,
    )

    async with maker() as db:
        room = await db.get(ChattingRoom, room_id)
        assert room is not None
        assert room.last_chatting_id == t2_character.id


async def test_equal_occurrence_time_advances_last_chatting_by_id(maker):
    event_time = datetime(2026, 9, 4, 9, 30, tzinfo=UTC)
    t1_id, room_id = await _seed_turn(maker, user_message="t1")
    await _set_turn_created_at(maker, t1_id, event_time)
    t2_id = await _admit_turn_in_room(
        maker,
        room_id,
        client_message_id="client-2",
        created_at=event_time,
    )
    await _bind_attempt(maker, t1_id, generation_job_id="job-1")
    await _bind_attempt(maker, t2_id, generation_job_id="job-2")

    for turn_id, job_id, text in (
        (t1_id, "job-1", "first"),
        (t2_id, "job-2", "second"),
    ):
        await _persist(
            maker,
            turn_id,
            _terminal(
                "output_ready",
                7,
                {"turnNo": 1, "segments": [{"segmentId": text, "text": text}]},
                generation_job_id=job_id,
            ),
            occurred_at=event_time,
        )

    histories = await _history(maker, room_id)
    final_character = histories[-1]
    async with maker() as db:
        room = await db.get(ChattingRoom, room_id)
        assert room is not None
        assert final_character.sender_type == "character"
        assert room.last_chatting_id == final_character.id
