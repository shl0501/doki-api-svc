from __future__ import annotations

import asyncio
from datetime import datetime
import json
from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from uuid import UUID

import httpx
import pytest
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    select,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401 — Base.metadata.create_all 이 모든 테이블을 보게 한다.
from app.db.base import Base
from app.models.character.character import Character
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.models.media.voice import Voice
from app.services.character import chat_svc
from app.services.chat_stream.ledger import (
    AdmitTurnResult,
    ChatStreamLedger,
    ClientMessageIdReused,
    InvalidLedgerTransition,
)
from app.services.chat_stream.types import GenerationExecutionMode, StreamTurnStatus

_HTTPX_ASYNC_CLIENT = httpx.AsyncClient


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(type_, compiler, **kw):  # noqa: ARG001
    # SQLite는 INTEGER PRIMARY KEY 만 자동증가한다. BIGINT 로 렌더하면 id 가 NULL 이 된다.
    return "INTEGER"


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


async def _seed_room(db: AsyncSession, *, nickname: str) -> tuple[Member, Character, ChattingRoom]:
    member = Member(nickname=nickname)
    voice = Voice(description=f"{nickname} voice")
    character = Character(name="캐릭터", handle=f"character-{nickname}", voice=voice)
    member_character = MemberCharacter(member=member, character=character)
    room = ChattingRoom(
        member=member,
        character=character,
        member_character=member_character,
    )
    db.add(room)
    await db.flush()
    return member, character, room


async def _file_engine(path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine


async def _seed_committed_turn(engine, *, nickname: str, client_message_id: str):
    maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as session:
        member, character, room = await _seed_room(session, nickname=nickname)
        result = await ChatStreamLedger.admit(
            session,
            member_id=member.id,
            character_id=character.id,
            chatting_room_id=room.id,
            client_message_id=client_message_id,
            user_message="안녕",
        )
        await session.commit()
        return member.id, character.id, room.id, result.turn.id


def test_chat_stream_turn_schema_and_migration_chain():
    table = ChatStreamTurn.__table__
    columns = table.c

    assert isinstance(columns.id.type, String)
    assert columns.id.type.length == 36
    assert isinstance(columns.member_id.type, BigInteger)
    assert isinstance(columns.character_id.type, BigInteger)
    assert isinstance(columns.chatting_room_id.type, BigInteger)
    assert isinstance(columns.client_message_id.type, String)
    assert columns.client_message_id.type.length == 128
    assert isinstance(columns.user_message.type, Text)
    assert isinstance(columns.chat_svc_run_id.type, String)
    assert columns.chat_svc_run_id.type.length == 128
    assert isinstance(columns.generation_job_id.type, String)
    assert columns.generation_job_id.type.length == 128
    assert isinstance(columns.generation_attempt.type, Integer)
    assert columns.generation_attempt.nullable is False
    assert columns.generation_attempt.default.arg == 0
    assert str(columns.generation_attempt.server_default.arg) == "0"
    assert isinstance(columns.execution_mode.type, String)
    assert columns.execution_mode.type.length == 16
    assert columns.execution_mode.nullable is True
    assert isinstance(columns.failure_code.type, String)
    assert columns.failure_code.type.length == 64
    assert columns.failure_code.nullable is True
    assert isinstance(columns.failure_retryable.type, Boolean)
    assert columns.failure_retryable.nullable is True
    assert isinstance(columns.status.type, String)
    assert columns.status.type.length == 24
    assert isinstance(columns.last_event_id.type, BigInteger)
    assert isinstance(columns.terminal_event_id.type, BigInteger)
    assert isinstance(columns.created_at.type, DateTime)
    assert columns.created_at.type.timezone is True
    assert isinstance(columns.updated_at.type, DateTime)
    assert columns.updated_at.type.timezone is True

    constraints = {constraint.name: constraint for constraint in table.constraints}
    assert "uq_chat_stream_turn_member_client_message" in constraints
    assert "ck_chat_stream_turn_status" in constraints
    assert isinstance(constraints["ck_chat_stream_turn_status"], CheckConstraint)
    assert "status IN ('pending','streaming','completed','failed')" in str(
        constraints["ck_chat_stream_turn_status"].sqltext
    )
    assert str(constraints["ck_chat_stream_turn_generation_attempt"].sqltext) == (
        "generation_attempt >= 0"
    )
    assert str(constraints["ck_chat_stream_turn_execution_mode"].sqltext) == (
        "execution_mode IS NULL OR execution_mode IN ('worker','inline')"
    )
    assert str(constraints["ck_chat_stream_turn_failure_pair"].sqltext) == (
        "(failure_code IS NULL AND failure_retryable IS NULL) OR "
        "(failure_code IS NOT NULL AND failure_retryable IS NOT NULL)"
    )

    indexes = {index.name: index for index in table.indexes}
    assert isinstance(indexes["ix_chat_stream_turn_status"], Index)
    assert isinstance(indexes["ix_chat_stream_turn_member_character_created"], Index)
    assert [
        expression.name
        for expression in indexes["ix_chat_stream_turn_unfinished_mode"].expressions
    ] == ["execution_mode", "status", "created_at", "id"]

    migration = run_path(
        str(Path(__file__).parents[1] / "alembic/versions/033_chat_stream_turn.py")
    )
    assert migration["revision"] == "033_chat_stream_turn"
    assert migration["down_revision"] == "032_chat_character_id"

    attempt_migration = run_path(
        str(Path(__file__).parents[1] / "alembic/versions/036_chat_stream_attempt.py")
    )
    assert attempt_migration["revision"] == "036_chat_stream_attempt"
    assert attempt_migration["down_revision"] == "035_character_handle_slug"


def test_generation_execution_mode_values_match_the_database_contract():
    assert GenerationExecutionMode.WORKER.value == "worker"
    assert GenerationExecutionMode.INLINE.value == "inline"


async def test_admit_normalizes_and_replays_by_member_client_id(db):
    member, character, room = await _seed_room(db, nickname="owner")

    result = await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id=" m-1 ",
        user_message=" 안녕 ",
    )
    assert result.created is True
    assert result.turn.status == StreamTurnStatus.PENDING
    assert result.turn.client_message_id == "m-1"
    assert result.turn.user_message == "안녕"

    replay = await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id="m-1",
        user_message="안녕",
    )
    assert replay.created is False
    assert replay.turn.id == result.turn.id


async def test_admit_rejects_reusing_client_message_id_for_different_request(db):
    member, character, room = await _seed_room(db, nickname="owner")
    await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id="m-1",
        user_message="안녕",
    )

    with pytest.raises(ClientMessageIdReused, match="m-1"):
        await ChatStreamLedger.admit(
            db,
            member_id=member.id,
            character_id=character.id,
            chatting_room_id=room.id,
            client_message_id=" m-1 ",
            user_message="다른 메시지",
        )


async def test_owned_hides_another_members_turn(db):
    member, character, room = await _seed_room(db, nickname="owner")
    other_member, _, other_room = await _seed_room(db, nickname="other")
    result = await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id="m-1",
        user_message="안녕",
    )

    assert (
        await ChatStreamLedger.owned(
            db,
            turn_id=result.turn.id,
            member_id=other_member.id,
            character_id=character.id,
        )
        is None
    )
    assert (
        await ChatStreamLedger.owned(
            db,
            turn_id=result.turn.id,
            member_id=member.id,
            character_id=character.id,
        )
    ).id == result.turn.id
    assert other_room.id != room.id


async def test_bind_run_and_advance_keep_cursor_monotonic(db):
    member, character, room = await _seed_room(db, nickname="owner")
    result = await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id="m-1",
        user_message="안녕",
    )

    bound = await ChatStreamLedger.bind_run(db, turn_id=result.turn.id, run_id="run-1")
    assert bound.chat_svc_run_id == "run-1"
    assert bound.status == StreamTurnStatus.PENDING

    advanced = await ChatStreamLedger.advance(
        db,
        turn_id=result.turn.id,
        event_id=4,
        generation_job_id="job-1",
    )
    assert advanced.status == StreamTurnStatus.STREAMING
    assert advanced.last_event_id == 4
    assert advanced.generation_job_id == "job-1"

    older = await ChatStreamLedger.advance(
        db,
        turn_id=result.turn.id,
        event_id=2,
        generation_job_id=None,
    )
    assert older.last_event_id == 4
    assert older.generation_job_id == "job-1"


async def test_unfinished_returns_only_pending_and_streaming_rows(db):
    member, character, room = await _seed_room(db, nickname="owner")
    pending = await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id="pending",
        user_message="첫째",
    )
    streaming = await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id="streaming",
        user_message="둘째",
    )
    await ChatStreamLedger.advance(db, turn_id=streaming.turn.id, event_id=1)
    completed = await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id="completed",
        user_message="셋째",
    )
    await ChatStreamLedger.mark_terminal(
        db,
        turn=completed.turn,
        event_id=2,
        status=StreamTurnStatus.COMPLETED,
    )
    failed = await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id="failed",
        user_message="넷째",
    )
    await ChatStreamLedger.mark_terminal(
        db,
        turn=failed.turn,
        event_id=3,
        status=StreamTurnStatus.FAILED,
    )

    rows = await ChatStreamLedger.unfinished(db)
    assert {row.id for row in rows} == {pending.turn.id, streaming.turn.id}
    assert {row.status for row in rows} == {
        StreamTurnStatus.PENDING,
        StreamTurnStatus.STREAMING,
    }


async def test_terminal_marking_is_idempotent_and_never_moves_backward(db):
    member, character, room = await _seed_room(db, nickname="owner")
    result = await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id="m-1",
        user_message="안녕",
    )

    locked = await ChatStreamLedger.lock_terminal(db, turn_id=result.turn.id)
    assert locked is not None
    assert locked.id == result.turn.id

    assert (
        await ChatStreamLedger.mark_terminal(
            db,
            turn=locked,
            event_id=8,
            status=StreamTurnStatus.COMPLETED,
        )
        is True
    )
    assert (
        await ChatStreamLedger.mark_terminal(
            db,
            turn=locked,
            event_id=8,
            status=StreamTurnStatus.FAILED,
        )
        is False
    )
    assert (
        await ChatStreamLedger.mark_terminal(
            db,
            turn=locked,
            event_id=7,
            status=StreamTurnStatus.FAILED,
        )
        is False
    )
    assert locked.status == StreamTurnStatus.COMPLETED
    assert locked.last_event_id == 8
    assert locked.terminal_event_id == 8
    assert isinstance(locked.created_at, datetime)
    assert isinstance(locked.updated_at, datetime)


async def test_concurrent_advance_preserves_the_highest_event_id(tmp_path):
    engine = await _file_engine(tmp_path / "advance-race.db")
    member_id, character_id, room_id, turn_id = await _seed_committed_turn(
        engine,
        nickname="advance-owner",
        client_message_id="advance-race",
    )
    read_barrier = asyncio.Barrier(2)
    high_committed = asyncio.Event()

    class CoordinatedSession(AsyncSession):
        def __init__(self, *args, event_id: int, **kwargs):
            super().__init__(*args, **kwargs)
            self.event_id = event_id

        async def get(self, entity, ident, *args, **kwargs):
            row = await super().get(entity, ident, *args, **kwargs)
            if entity is ChatStreamTurn:
                await read_barrier.wait()
            return row

        async def flush(self, *args, **kwargs):
            if self.event_id == 10:
                await high_committed.wait()
            return await super().flush(*args, **kwargs)

        async def commit(self):
            result = await super().commit()
            if self.event_id == 20:
                high_committed.set()
            return result

    async def advance(session: AsyncSession, event_id: int):
        try:
            result = await ChatStreamLedger.advance(
                session,
                turn_id=turn_id,
                event_id=event_id,
            )
            await session.commit()
            return result
        except BaseException:
            await session.rollback()
            raise

    async with (
        CoordinatedSession(engine, expire_on_commit=False, event_id=10) as lower,
        CoordinatedSession(engine, expire_on_commit=False, event_id=20) as higher,
    ):
        results = await asyncio.gather(
            advance(lower, 10),
            advance(higher, 20),
        )

    async with AsyncSession(engine, expire_on_commit=False) as verify:
        row = await verify.get(ChatStreamTurn, turn_id)

    assert all(result.last_event_id >= event_id for result, event_id in zip(results, (10, 20)))
    assert row.last_event_id == 20
    assert row.status == StreamTurnStatus.STREAMING
    await engine.dispose()


async def test_concurrent_duplicate_admissions_replay_one_turn(tmp_path):
    engine = await _file_engine(tmp_path / "admission-race.db")
    member_id, character_id, room_id, _ = await _seed_committed_turn(
        engine,
        nickname="admission-owner",
        client_message_id="seed",
    )
    read_barrier = asyncio.Barrier(2)

    class CoordinatedSession(AsyncSession):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._admission_read_paused = False

        async def scalar(self, statement, *args, **kwargs):
            result = await super().scalar(statement, *args, **kwargs)
            if not self._admission_read_paused:
                self._admission_read_paused = True
                await read_barrier.wait()
            return result

    async def admit_duplicate(session: AsyncSession):
        try:
            result = await ChatStreamLedger.admit(
                session,
                member_id=member_id,
                character_id=character_id,
                chatting_room_id=room_id,
                client_message_id="duplicate-race",
                user_message=" 안녕 ",
            )
            await session.commit()
            return result
        except BaseException as exc:
            await session.rollback()
            return exc

    async with (
        CoordinatedSession(engine, expire_on_commit=False) as first,
        CoordinatedSession(engine, expire_on_commit=False) as second,
    ):
        results = await asyncio.gather(
            admit_duplicate(first),
            admit_duplicate(second),
        )

    assert all(isinstance(result, AdmitTurnResult) for result in results), repr(results)
    assert sorted(result.created for result in results) == [False, True]
    assert len({result.turn.id for result in results}) == 1

    async with AsyncSession(engine, expire_on_commit=False) as verify:
        rows = list(
            await verify.scalars(
                select(ChatStreamTurn).where(
                    ChatStreamTurn.member_id == member_id,
                    ChatStreamTurn.client_message_id == "duplicate-race",
                )
            )
        )

    assert len(rows) == 1
    await engine.dispose()


async def test_newer_terminal_event_advances_cursors_without_changing_status(db):
    member, character, room = await _seed_room(db, nickname="terminal-owner")
    result = await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id="terminal-cursor",
        user_message="안녕",
    )

    assert (
        await ChatStreamLedger.mark_terminal(
            db,
            turn=result.turn,
            event_id=8,
            status=StreamTurnStatus.COMPLETED,
        )
        is True
    )
    assert (
        await ChatStreamLedger.mark_terminal(
            db,
            turn=result.turn,
            event_id=7,
            status=StreamTurnStatus.FAILED,
        )
        is False
    )
    assert (
        await ChatStreamLedger.mark_terminal(
            db,
            turn=result.turn,
            event_id=8,
            status=StreamTurnStatus.FAILED,
        )
        is False
    )
    assert (
        await ChatStreamLedger.mark_terminal(
            db,
            turn=result.turn,
            event_id=9,
            status=StreamTurnStatus.FAILED,
        )
        is False
    )
    assert result.turn.status == StreamTurnStatus.COMPLETED
    assert result.turn.last_event_id == 9
    assert result.turn.terminal_event_id == 9


async def test_accepted_identity_is_idempotent_and_reopens_only_retryable_failure(db):
    member, character, room = await _seed_room(db, nickname="attempt-owner")
    result = await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id="attempt-client",
        user_message="안녕",
    )

    accepted = await ChatStreamLedger.record_accepted(
        db,
        turn_id=result.turn.id,
        event_id=1,
        generation_job_id="job-1",
        attempt=1,
        execution_mode=GenerationExecutionMode.INLINE,
    )
    replay = await ChatStreamLedger.record_accepted(
        db,
        turn_id=result.turn.id,
        event_id=2,
        generation_job_id="job-1",
        attempt=1,
        execution_mode=GenerationExecutionMode.INLINE,
    )

    assert replay is accepted
    assert replay.status == StreamTurnStatus.STREAMING
    assert replay.generation_job_id == "job-1"
    assert replay.generation_attempt == 1
    assert replay.execution_mode == GenerationExecutionMode.INLINE.value
    assert replay.last_event_id == 2

    assert await ChatStreamLedger.record_terminal_failure(
        db,
        turn=replay,
        event_id=3,
        attempt=1,
        code="RETRYABLE_FAILURE",
        retryable=True,
    )
    reopened = await ChatStreamLedger.record_accepted(
        db,
        turn_id=replay.id,
        event_id=4,
        generation_job_id="job-2",
        attempt=2,
        execution_mode=GenerationExecutionMode.WORKER,
    )

    assert reopened.status == StreamTurnStatus.STREAMING
    assert reopened.generation_job_id == "job-2"
    assert reopened.generation_attempt == 2
    assert reopened.execution_mode == GenerationExecutionMode.WORKER.value
    assert reopened.failure_code is None
    assert reopened.failure_retryable is None
    assert reopened.terminal_event_id is None

    with pytest.raises(InvalidLedgerTransition):
        await ChatStreamLedger.record_accepted(
            db,
            turn_id=reopened.id,
            event_id=5,
            generation_job_id="older-job",
            attempt=1,
            execution_mode=GenerationExecutionMode.WORKER,
        )


async def test_accepted_rejects_conflicting_or_nonretryable_attempt_transitions(db):
    member, character, room = await _seed_room(db, nickname="attempt-guard")
    result = await ChatStreamLedger.admit(
        db,
        member_id=member.id,
        character_id=character.id,
        chatting_room_id=room.id,
        client_message_id="attempt-guard-client",
        user_message="hello",
    )
    turn = await ChatStreamLedger.record_accepted(
        db,
        turn_id=result.turn.id,
        event_id=1,
        generation_job_id="job-1",
        attempt=1,
        execution_mode=GenerationExecutionMode.WORKER,
    )

    with pytest.raises(InvalidLedgerTransition):
        await ChatStreamLedger.record_accepted(
            db,
            turn_id=turn.id,
            event_id=2,
            generation_job_id="conflicting-job",
            attempt=1,
            execution_mode=GenerationExecutionMode.WORKER,
        )

    assert await ChatStreamLedger.record_terminal_failure(
        db,
        turn=turn,
        event_id=3,
        attempt=1,
        code="FINAL_FAILURE",
        retryable=False,
    )
    with pytest.raises(InvalidLedgerTransition):
        await ChatStreamLedger.record_accepted(
            db,
            turn_id=turn.id,
            event_id=4,
            generation_job_id="job-2",
            attempt=2,
            execution_mode=GenerationExecutionMode.WORKER,
        )
    with pytest.raises(ValueError, match="positive integer"):
        await ChatStreamLedger.record_accepted(
            db,
            turn_id=turn.id,
            event_id=5,
            generation_job_id="older-job",
            attempt=0,
            execution_mode=GenerationExecutionMode.WORKER,
        )


async def test_unfinished_worker_excludes_inline_and_unknown_attempts(db):
    member, character, room = await _seed_room(db, nickname="worker-filter")
    turns = []
    for index in range(3):
        result = await ChatStreamLedger.admit(
            db,
            member_id=member.id,
            character_id=character.id,
            chatting_room_id=room.id,
            client_message_id=f"worker-filter-{index}",
            user_message=f"message-{index}",
        )
        turns.append(result.turn)
    await ChatStreamLedger.record_accepted(
        db,
        turn_id=turns[0].id,
        event_id=1,
        generation_job_id="worker-job",
        attempt=1,
        execution_mode=GenerationExecutionMode.WORKER,
    )
    await ChatStreamLedger.record_accepted(
        db,
        turn_id=turns[1].id,
        event_id=1,
        generation_job_id="inline-job",
        attempt=1,
        execution_mode=GenerationExecutionMode.INLINE,
    )

    assert [turn.id for turn in await ChatStreamLedger.unfinished_worker(db)] == [
        turns[0].id
    ]


CHARACTER_UID = UUID("11111111-1111-4111-8111-111111111111")
CHAPTER_UID = UUID("21111111-1111-4111-8111-111111111111")


def _install_chat_client(monkeypatch, handler):
    """가짜 chat-svc 전송을 꽂는다 — 주입 지점은 `set_transport`의 모듈 전역이다.

    monkeypatch 가 teardown 에 `_transport` 를 원래 값으로 되돌리므로 명시적
    해제가 필요 없다. MockTransport 는 소켓을 열지 않아 client 를 닫지 않아도
    자원이 새지 않는다.
    """
    from app.config import Settings
    from app.services.character.chat_svc_http import ChatSvcRest

    client = _HTTPX_ASYNC_CLIENT(transport=httpx.MockTransport(handler))
    settings = Settings(
        _env_file=None,
        chat_svc_base_url="http://chat-svc.test",
        chat_svc_internal_token="internal-secret",
    )
    monkeypatch.setattr(chat_svc, "_transport", ChatSvcRest(client, settings))


@pytest.mark.parametrize(
    ("character_slug", "chapter_slug"),
    [
        (None, None),
        ("duplicate-slug", "duplicate-slug"),
        ("changed-character-slug", "changed-chapter-slug"),
    ],
)
async def test_ensure_run_uses_uid_paths_chapter_uid_and_trusted_user_header(
    monkeypatch, character_slug, chapter_slug
):
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "characterUid": str(CHARACTER_UID),
                    "characterSlug": character_slug,
                    "chapters": [
                        {
                            "chapterUid": str(CHAPTER_UID),
                            "chapterSlug": chapter_slug,
                            "status": "AVAILABLE",
                            "activeRunId": None,
                        }
                    ],
                },
            )
        return httpx.Response(201, json={"runId": "run-uid"})

    _install_chat_client(monkeypatch, handler)
    monkeypatch.setattr(
        chat_svc,
        "get_settings",
        lambda: SimpleNamespace(
            chat_svc_internal_token="internal-secret",
            chat_svc_timeout_seconds=3,
        ),
    )
    voice_id = "61a12029-bc92-4753-97b5-1eb3c71b962c"
    monkeypatch.setattr(
        chat_svc, "_voice_set_for", lambda character_id: _async_value(voice_id)
    )
    monkeypatch.setattr(chat_svc, "_display_name_for", lambda member_id: _async_value("김도키"))
    monkeypatch.setattr(chat_svc, "_remember_base", lambda *args: _async_value(None))
    # 어느 챕터를 열지와 어느 run 을 이어받을지는 우리가 정한다(ADR-0017). 그 계산은
    # `tests/services/test_chat_svc.py` 가 검사하고, 여기서는 UID 경로와 헤더만 본다.
    monkeypatch.setattr(
        chat_svc,
        "_next_chapter",
        lambda *args: _async_value(chat_svc._NextChapter(str(CHAPTER_UID), None)),
    )

    run_id = await chat_svc.ensure_run(7, 91, CHARACTER_UID)

    assert run_id == "run-uid"
    assert [request.url.path for request in requests] == [
        f"/v1/me/characters/{CHARACTER_UID}/journey",
        f"/v1/me/characters/{CHARACTER_UID}/chapters/{CHAPTER_UID}/session",
    ]
    assert all(request.headers["X-User-Id"] == "7" for request in requests)
    assert all(
        request.headers["X-RQC-Internal-Token"] == "internal-secret"
        for request in requests
    )
    session_request = requests[-1]
    idempotency_key = session_request.headers["Idempotency-Key"]
    assert len(idempotency_key) == 32
    assert all(character in "0123456789abcdef" for character in idempotency_key)
    assert json.loads(session_request.content) == {
        "voiceSet": voice_id,
        "userDisplayName": "김도키",
    }
    for metadata in (character_slug, chapter_slug):
        if metadata:
            assert all(metadata not in str(request.url) for request in requests)
    assert all(str(91) not in request.url.path for request in requests)


async def _async_value(value):
    return value


@pytest.mark.parametrize(
    ("failure_at", "status_code"),
    [
        ("journey", 404),
        ("session", 400),
        ("session", 500),
        ("timeout", None),
    ],
)
async def test_uid_failures_do_not_retry_with_slug_or_ledger_id(
    monkeypatch, failure_at, status_code
):
    paths: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.method == "GET":
            if failure_at == "journey":
                return httpx.Response(status_code)
            return httpx.Response(
                200,
                json={
                    "chapters": [
                        {
                            "chapterUid": str(CHAPTER_UID),
                            "chapterSlug": "fallback-must-not-be-used",
                            "status": "FAILED",
                        }
                    ]
                },
            )
        if failure_at == "timeout":
            raise httpx.ReadTimeout("session timed out", request=request)
        return httpx.Response(status_code)

    _install_chat_client(monkeypatch, handler)
    monkeypatch.setattr(chat_svc, "_voice_set_for", lambda character_id: _async_value(None))
    monkeypatch.setattr(
        chat_svc,
        "_display_name_for",
        lambda member_id: _async_value(None),
    )
    monkeypatch.setattr(
        chat_svc,
        "_next_chapter",
        lambda *args: _async_value(chat_svc._NextChapter(str(CHAPTER_UID), None)),
    )

    assert await chat_svc.ensure_run(7, 91, CHARACTER_UID) is None
    assert all(str(CHARACTER_UID) in path for path in paths)
    assert all("fallback-must-not-be-used" not in path for path in paths)
    assert all("/91/" not in path for path in paths)
    # journey 는 열린 run 을 찾는 데 한 번만 쓴다 — 챕터 선택은 로컬이다(ADR-0017).
    assert len(paths) == (1 if failure_at == "journey" else 2)


async def test_journey_and_active_run_use_character_uid_without_slug_fallback(monkeypatch):
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json={
                "characterUid": str(CHARACTER_UID),
                "characterSlug": None,
                "chapters": [
                    {
                        "chapterUid": str(CHAPTER_UID),
                        "chapterSlug": None,
                        "status": "PASSED",
                        "activeRunId": "run-active",
                    }
                ],
            },
        )

    _install_chat_client(monkeypatch, handler)

    # journey 는 이제 "열린 run 이 있나"만 묻는다 — 단계는 우리가 소유한다(ADR-0017).
    assert await chat_svc.active_run(7, CHARACTER_UID) == "run-active"
    assert [request.url.path for request in requests] == [
        f"/v1/me/characters/{CHARACTER_UID}/journey",
    ]
    assert all(request.headers["X-User-Id"] == "7" for request in requests)


async def test_call_reset_uses_uid_remotely_and_numeric_id_only_for_local_accumulation(
    monkeypatch,
):
    paths: list[str] = []
    accumulated: list[tuple[int, int, str, dict | None]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path.endswith("/journey"):
            return httpx.Response(
                200,
                json={"chapters": [{"activeRunId": "run-reset"}]},
            )
        return httpx.Response(200, json={"turn": {"used": 2}})

    async def accumulate(member_id: int, character_id: int, run_id: str, body: dict | None):
        accumulated.append((member_id, character_id, run_id, body))

    _install_chat_client(monkeypatch, handler)
    # 정산 반영은 원장을 거치므로 run_id 와 정산 본문 전체를 나른다(ADR-0017) —
    # 예전에는 4축만 넘겼다.
    settlement = {"relationship": {"axes": {"trust": 3}}, "settlement": {"outcome": "PASS"}}
    monkeypatch.setattr(chat_svc, "_finalize_raw", lambda *args: _async_value(settlement))
    monkeypatch.setattr(chat_svc, "_accumulate", accumulate)

    await chat_svc._close_active_run(7, 91, CHARACTER_UID)

    assert paths == [
        f"/v1/me/characters/{CHARACTER_UID}/journey",
        "/v1/runs/run-reset",
    ]
    assert accumulated == [(7, 91, "run-reset", settlement)]
    assert all("/91/" not in path for path in paths)


async def test_call_reset_deduplicates_by_character_uid(monkeypatch):
    release = asyncio.Event()

    async def blocked_close(*args):  # noqa: ARG001
        await release.wait()

    chat_svc._resets.clear()
    monkeypatch.setattr(chat_svc, "_close_active_run", blocked_close)

    chat_svc.reset_for_new_call(7, 91, CHARACTER_UID)
    await asyncio.sleep(0)
    task = chat_svc._resets[(7, CHARACTER_UID)]
    chat_svc.reset_for_new_call(7, 999, CHARACTER_UID)

    assert chat_svc._resets[(7, CHARACTER_UID)] is task
    release.set()
    await task
    chat_svc._resets.clear()
