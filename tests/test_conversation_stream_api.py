from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy import BigInteger, select
from starlette.requests import ClientDisconnect

import app.models  # noqa: F401
from app.api.deps import get_required_member_id
from app.api.schemas.chat_stream import ChatStreamRequest
from app.db.base import Base
from app.models.character.character import Character
from app.models.character.character_chapter import CharacterChapter
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.member.member import Member
from app.models.media.voice import Voice
from app.services.chat_stream.context import ChatStreamNotAvailable, resolve_stream_context
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.persistence import TerminalPersistenceOutcome
from app.services.chat_stream.types import StreamTurnStatus
from app.services.chat_stream.upstream import ManagedUpstream
from app.api.routes import conversation_stream
from app.main import create_app


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(type_, compiler, **kw):  # noqa: ARG001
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


async def _seed_character(
    db: AsyncSession, *, handle: str, chat_ready: bool
) -> Character:
    character = Character(
        name="캐릭터",
        handle=handle,
        voice=Voice(description=f"{handle} voice"),
    )
    if chat_ready:
        character.chapters.extend(
            CharacterChapter(
                number=number,
                title=f"{number}장",
                goal=f"{number}장 목표",
                turn_limit=15,
                chat_chapter_revision=f"chapter-{number}-v1",
                synced_at=datetime.now(timezone.utc),
            )
            for number in (1, 2, 3)
        )
    db.add(character)
    await db.flush()
    return character


class BytesStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


class HangingAfterFirstStream(BytesStream):
    async def __aiter__(self):
        if self.chunks:
            yield self.chunks[0]
        await asyncio.Event().wait()


class BlockingBeforeAcceptedStream(BytesStream):
    async def __aiter__(self):
        await asyncio.Event().wait()
        yield b""  # pragma: no cover


class FakeRecovery:
    def __init__(self):
        self.scheduled: list[str] = []

    def schedule(self, turn_id: str) -> None:
        self.scheduled.append(turn_id)


class FakeUpstream:
    def __init__(
        self,
        chunks: list[bytes],
        *,
        status_code: int = 200,
        headers=None,
        stream_type=BytesStream,
    ):
        self.chunks = chunks
        self.status_code = status_code
        self.headers = headers or {"Content-Type": "text/event-stream"}
        self.stream_type = stream_type
        self.message_calls: list[dict[str, object]] = []
        self.events_calls: list[dict[str, object]] = []
        self.streams: list[BytesStream] = []

    async def open_message(self, **kwargs):
        self.message_calls.append(kwargs)
        stream = self.stream_type(self.chunks)
        self.streams.append(stream)
        return ManagedUpstream(
            httpx.Response(self.status_code, headers=self.headers, stream=stream)
        )

    async def open_events(self, **kwargs):
        self.events_calls.append(kwargs)
        stream = self.stream_type(self.chunks)
        self.streams.append(stream)
        return ManagedUpstream(
            httpx.Response(self.status_code, headers=self.headers, stream=stream)
        )


def _accepted(
    job_id: str = "job-1",
    *,
    event_id: int = 1,
    mode: str = "inline",
    attempt: int = 1,
) -> bytes:
    return (
        f'id: {event_id}\nevent: accepted\ndata: {{"generationJobId":"{job_id}",'
        f'"turnNo":1,"status":"accepted","attempt":{attempt},'
        f'"executionMode":"{mode}"}}\n\n'
    ).encode()


def _failed(
    job_id: str = "job-1", *, event_id: int = 2, attempt: int = 1
) -> bytes:
    return (
        f'id: {event_id}\nevent: failed\ndata: {{"generationJobId":"{job_id}",'
        f'"turnNo":1,"attempt":{attempt},"errorCode":"TEST_FAILURE",'
        '"retryable":false}\n\n'
    ).encode()


def _output_ready(
    job_id: str = "job-1",
    *,
    event_id: int = 2,
    attempt: int = 1,
    text: str = "hello",
) -> bytes:
    return (
        f'id: {event_id}\nevent: output_ready\ndata: {{"generationJobId":"{job_id}",'
        f'"turnNo":1,"attempt":{attempt},"segments":['
        f'{{"segmentId":"segment-1","text":"{text}"}}]}}\n\n'
    ).encode()


class FailingUpstream(FakeUpstream):
    def __init__(self, chunks: list[bytes], *, error: Exception):
        super().__init__(chunks)
        self.error = error

    async def open_message(self, **kwargs):  # noqa: ARG002
        raise self.error

    async def open_events(self, **kwargs):  # noqa: ARG002
        raise self.error


class FlakyUpstream(FakeUpstream):
    def __init__(self, chunks: list[bytes]):
        super().__init__(chunks)
        self.attempts = 0

    async def open_message(self, **kwargs):
        self.attempts += 1
        if self.attempts == 1:
            raise conversation_stream.ChatStreamUnavailable("connect failed")
        return await super().open_message(**kwargs)


class TrackingFactory:
    def __init__(self, factory):
        self.factory = factory
        self.open_sessions = 0
        self.total_sessions = 0

    def __call__(self):
        return _TrackedSession(self, self.factory())


class _TrackedSession:
    def __init__(self, owner: TrackingFactory, context):
        self.owner = owner
        self.context = context

    async def __aenter__(self):
        session = await self.context.__aenter__()
        self.owner.open_sessions += 1
        self.owner.total_sessions += 1
        return session

    async def __aexit__(self, *args):
        try:
            return await self.context.__aexit__(*args)
        finally:
            self.owner.open_sessions -= 1


def _asgi_request(
    app: FastAPI,
    *,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
    receive=None,
) -> Request:
    scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "method": method,
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "headers": [
                (name.lower().encode(), value.encode())
                for name, value in (headers or {}).items()
            ],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
            "app": app,
        }
    if receive is None:
        async def receive():
            await asyncio.Event().wait()
    return Request(scope, receive=receive)


@pytest.fixture
async def maker():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield session_maker
    await engine.dispose()


async def _seed_member_and_character(
    maker: async_sessionmaker[AsyncSession], *, delegated: bool = True
) -> Character:
    async with maker() as session:
        session.add(Member(id=42, nickname="owner"))
        character = await _seed_character(
            session,
            handle="luna" if delegated else "local",
            chat_ready=delegated,
        )
        await session.commit()
        return character


async def _seed_turn(
    maker: async_sessionmaker[AsyncSession],
    *,
    member_id: int = 42,
    handle: str = "luna",
    generation_job_id: str | None = None,
) -> tuple[Character, str]:
    async with maker() as session:
        session.add(Member(id=member_id, nickname=f"owner-{member_id}"))
        character = await _seed_character(
            session, handle=handle, chat_ready=True
        )
        context = await resolve_stream_context(
            session, member_id=member_id, character_ref=handle
        )
        admitted = await ChatStreamLedger.admit(
            session,
            member_id=member_id,
            character_id=context.character_id,
            chatting_room_id=context.chatting_room_id,
            client_message_id="client-seeded",
            user_message="hello",
        )
        await ChatStreamLedger.bind_run(
            session, turn_id=admitted.turn.id, run_id="run-seeded"
        )
        if generation_job_id is not None:
            admitted.turn.generation_job_id = generation_job_id
            admitted.turn.generation_attempt = 1
            admitted.turn.execution_mode = "worker"
            admitted.turn.status = StreamTurnStatus.STREAMING
        await session.commit()
        return character, admitted.turn.id


def _stream_app(
    monkeypatch, *, upstream, capacity, recovery, session_factory=None, member_id=42
):
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    app.state.chat_stream_upstream = upstream
    app.state.chat_stream_capacity = capacity
    app.state.chat_stream_recovery = recovery
    app.dependency_overrides[get_required_member_id] = lambda: member_id
    if session_factory is not None:
        monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", session_factory)
    return app, get_settings


async def _request(app: FastAPI, method: str, url: str, **kwargs) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
        return await client.request(method, url, **kwargs)


def test_stream_request_trims_text_and_rejects_whitespace_or_oversized_values():
    body = ChatStreamRequest(
        message="  hello  ",
        client_message_id="  client-1  ",
        stage=2,
        tts_client_id="  tts-1  ",
    )

    assert body.message == "hello"
    assert body.client_message_id == "client-1"
    assert body.stage == 2
    assert body.tts_client_id == "tts-1"

    with pytest.raises(ValidationError):
        ChatStreamRequest(message="   ", client_message_id="client-1")
    with pytest.raises(ValidationError):
        ChatStreamRequest(message="x" * 4001, client_message_id="client-1")
    with pytest.raises(ValidationError):
        ChatStreamRequest(message="hello", client_message_id=" " * 129)
    with pytest.raises(ValidationError):
        ChatStreamRequest(message="hello", client_message_id="client-1", tts_client_id=" ")


@pytest.mark.asyncio
async def test_message_http_validation_does_not_echo_invalid_user_text(monkeypatch):
    cases = (
        (
            {
                "message": {"private": "message-stream-user-secret-9d22e612"},
                "client_message_id": "valid-client",
            },
            "message",
            "message-stream-user-secret-9d22e612",
        ),
        (
            {
                "message": "valid",
                "client_message_id": {
                    "private": "client-message-id-secret-4c1e"
                },
            },
            "client_message_id",
            "client-message-id-secret-4c1e",
        ),
        (
            {
                "message": "valid",
                "client_message_id": "valid-client",
                "tts_client_id": {"private": "tts-client-id-secret-7ab2"},
            },
            "tts_client_id",
            "tts-client-id-secret-7ab2",
        ),
    )
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_required_member_id] = lambda: 42
    try:
        for payload, field, secret in cases:
            response = await _request(
                app,
                "POST",
                "/api/v1/conversations/luna/messages:stream",
                json=payload,
            )
            assert response.status_code == 422
            assert response.json() == {
                "detail": [
                    {
                        "type": "string_type",
                        "loc": ["body", field],
                    }
                ]
            }
            assert secret not in response.text
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_disabled_post_is_hidden_before_any_stream_resource_lookup(monkeypatch):
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "false")
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_required_member_id] = lambda: 42

    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/character-1/messages:stream",
            json={"message": "hello", "client_message_id": "client-1"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_missing_authorization_returns_401_before_character_or_upstream_lookup(monkeypatch):
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()

    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/character-1/messages:stream",
            json={"message": "x" * 4001, "client_message_id": "client-1"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_stream_context_resolves_numeric_id_and_handle_to_immutable_scalars(db):
    delegated = await _seed_character(db, handle="luna", chat_ready=True)
    await db.commit()

    by_id = await resolve_stream_context(db, member_id=42, character_ref=str(delegated.id))
    by_handle = await resolve_stream_context(db, member_id=42, character_ref="luna")

    assert by_id == by_handle
    assert by_id.character_id == delegated.id
    assert by_id.character_handle == "luna"
    assert by_id.character_uid == delegated.character_uid
    assert by_id.chatting_room_id > 0

    with pytest.raises(AttributeError):
        by_id.character_id = 99


@pytest.mark.asyncio
async def test_stream_context_rejects_missing_and_non_delegated_characters(db):
    non_delegated = await _seed_character(db, handle="local", chat_ready=False)
    await db.commit()

    with pytest.raises(HTTPException) as missing:
        await resolve_stream_context(db, member_id=42, character_ref="missing")
    assert missing.value.status_code == 404

    with pytest.raises(ChatStreamNotAvailable) as unavailable:
        await resolve_stream_context(
            db, member_id=42, character_ref=str(non_delegated.id)
        )
    assert unavailable.value.status_code == 409
    assert unavailable.value.detail == {"code": "CHAT_STREAM_NOT_AVAILABLE"}


@pytest.mark.asyncio
async def test_post_stream_admits_and_relays_canonical_frames_with_trusted_arguments(
    monkeypatch, maker
):
    character = await _seed_member_and_character(maker)
    upstream_frames = [
        _accepted(),
        b": keepalive\n\n",
        b'event: draft_delta\ndata: {"generationJobId":"job-1","turnNo":1,'
        b'"attempt":1,"draftId":"draft-1","seq":0,"text":"hi"}\n\n',
        _output_ready(event_id=2),
    ]
    upstream = FakeUpstream(upstream_frames, headers={
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "X-Request-Id": "request-1",
    })
    recovery = FakeRecovery()

    async def fake_ensure_run(member_id, character_id, character_uid):
        assert (member_id, character_id, character_uid) == (
            42,
            character.id,
            character.character_uid,
        )
        return "run-1"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=2),
        recovery=recovery,
        session_factory=maker,
    )

    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={
                "message": "  hello  ",
                "client_message_id": "  client-1  ",
                "stage": 2,
                "tts_client_id": "  tts-1  ",
            },
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache, no-transform"
    assert response.headers["x-chat-turn-id"]
    assert response.content == (
        b'id: 1\nevent: accepted\ndata: {"generationJobId":"job-1",'
        b'"turnNo":1,"attempt":1,"status":"accepted",'
        b'"executionMode":"inline"}\n\n'
        + b": keepalive\n\n"
        + b'event: draft_delta\ndata: {"generationJobId":"job-1",'
        b'"turnNo":1,"attempt":1,"draftId":"draft-1","seq":0,'
        b'"text":"hi"}\n\n'
        + _output_ready(event_id=2)
    )
    assert upstream.message_calls == [{
        "member_id": 42,
        "run_id": "run-1",
        "user_message": "hello",
        "client_message_id": "client-1",
        "tts_client_id": "tts-1",
    }]
    assert recovery.scheduled == []
    assert upstream.streams[0].closed is True


@pytest.mark.asyncio
async def test_accepted_commit_precedes_asgi_response_start(monkeypatch, maker):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([_accepted(), _failed()])
    events: list[str] = []
    real_persist_accepted = conversation_stream.persist_accepted

    async def observed_persist(session_factory, turn_id, frame):
        await real_persist_accepted(session_factory, turn_id, frame)
        events.append("accepted.persisted")

    async def ensure_run(*args):  # noqa: ARG001
        return "run-order"

    monkeypatch.setattr(conversation_stream, "persist_accepted", observed_persist)
    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=FakeRecovery(),
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="POST",
        path="/api/v1/conversations/luna/messages:stream",
    )
    response = await conversation_stream.stream_message(
        request,
        character_ref="luna",
        body=ChatStreamRequest(message="hello", client_message_id="order-1"),
        member_id=42,
    )

    async def receive():
        await asyncio.Event().wait()

    async def send(message):
        if message["type"] == "http.response.start":
            events.append("response.start")

    try:
        await response(request.scope, receive, send)
    finally:
        get_settings.cache_clear()

    assert events[:2] == ["accepted.persisted", "response.start"]


@pytest.mark.asyncio
async def test_accepted_persistence_failure_returns_non_200_without_sse(
    monkeypatch, maker, caplog
):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([_accepted()])
    secrets = (
        "secret-user-message",
        "secret-generated-text",
        "https://private.example/secret",
        "secret-upstream-token",
        "secret-upstream-body",
    )

    async def ensure_run(*args):  # noqa: ARG001
        return "run-failure"

    async def fail_accepted(*args, **kwargs):  # noqa: ARG001
        raise RuntimeError("database failure with " + " ".join(secrets))

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run)
    monkeypatch.setattr(conversation_stream, "persist_accepted", fail_accepted)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=FakeRecovery(),
        session_factory=maker,
    )
    caplog.set_level("ERROR", logger=conversation_stream.__name__)
    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={
                "message": secrets[0],
                "client_message_id": "persist-failure",
            },
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 503
    assert response.json() == {
        "detail": {"code": "PLATFORM_PERSISTENCE_FAILED", "retryable": True}
    }
    assert not response.headers["content-type"].startswith("text/event-stream")
    assert upstream.streams[0].closed is True
    records = [
        record
        for record in caplog.records
        if record.getMessage() == "chat stream accepted persistence failed"
    ]
    assert len(records) == 1
    assert records[0].exc_info is None
    assert "Traceback" not in caplog.text
    assert all(secret not in caplog.text for secret in secrets)


@pytest.mark.asyncio
async def test_disconnect_before_accepted_closes_upstream_without_recovery(
    monkeypatch, maker
):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([], stream_type=BlockingBeforeAcceptedStream)
    capacity = StreamCapacity(limit=1)
    recovery = FakeRecovery()

    async def ensure_run(*args):  # noqa: ARG001
        return "run-preaccepted-disconnect"

    async def receive():
        return {"type": "http.disconnect"}

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=capacity,
        recovery=recovery,
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="POST",
        path="/api/v1/conversations/luna/messages:stream",
        receive=receive,
    )
    try:
        with pytest.raises(ClientDisconnect):
            await asyncio.wait_for(
                conversation_stream.stream_message(
                    request,
                    character_ref="luna",
                    body=ChatStreamRequest(
                        message="hello",
                        client_message_id="preaccepted-disconnect",
                    ),
                    member_id=42,
                ),
                timeout=0.5,
            )
    finally:
        get_settings.cache_clear()

    assert len(upstream.streams) == 1
    assert upstream.streams[0].closed is True
    assert capacity.active == 0
    assert recovery.scheduled == []


@pytest.mark.asyncio
async def test_disconnect_racing_with_accepted_worker_schedules_recovery(
    monkeypatch, maker
):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([])
    capacity = StreamCapacity(limit=1)
    recovery = FakeRecovery()

    async def ensure_run(*args):  # noqa: ARG001
        return "run-accepted-race"

    async def accepted_preparation(
        managed, *, turn_id, max_frame_bytes, relay_state  # noqa: ARG001
    ):
        relay_state.accepted_persisted = True
        relay_state.contract.generation_job_id = "job-accepted-race"
        relay_state.contract.attempt = 1
        relay_state.contract.execution_mode = (
            conversation_stream.GenerationExecutionMode.WORKER
        )
        return object(), object()

    async def receive():
        return {"type": "http.disconnect"}

    monkeypatch.setattr(
        conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run
    )
    monkeypatch.setattr(
        conversation_stream, "_prepare_post_stream", accepted_preparation
    )
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=capacity,
        recovery=recovery,
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="POST",
        path="/api/v1/conversations/luna/messages:stream",
        receive=receive,
    )
    try:
        with pytest.raises(ClientDisconnect):
            await conversation_stream.stream_message(
                request,
                character_ref="luna",
                body=ChatStreamRequest(
                    message="hello",
                    client_message_id="accepted-race",
                ),
                member_id=42,
            )
    finally:
        get_settings.cache_clear()

    async with maker() as session:
        turn_id = await session.scalar(
            select(ChatStreamTurn.id).where(
                ChatStreamTurn.client_message_id == "accepted-race"
            )
        )
    assert recovery.scheduled == [turn_id]
    assert upstream.streams[0].closed is True
    assert capacity.active == 0


@pytest.mark.asyncio
async def test_output_ready_schedules_message_finalize_exactly_once(monkeypatch, maker):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([_accepted(), _output_ready(event_id=2)])
    finalize_calls: list[tuple[int, int, str, int | None]] = []

    async def ensure_run(*args):  # noqa: ARG001
        return "run-finalize"

    def schedule_finalize(member_id, character_id, run_id, *, turn_no=None):
        finalize_calls.append((member_id, character_id, run_id, turn_no))

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run)
    monkeypatch.setattr(conversation_stream.chat_svc, "schedule_finalize", schedule_finalize)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=FakeRecovery(),
        session_factory=maker,
    )
    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "finalize-1"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert finalize_calls == [(42, 1, "run-finalize", 1)]


@pytest.mark.asyncio
async def test_replayed_output_ready_is_relayed_without_scheduling_finalize(
    monkeypatch, maker
):
    _, turn_id = await _seed_turn(maker, generation_job_id="job-replay")
    async with maker() as session:
        turn = await session.get(ChatStreamTurn, turn_id)
        assert turn is not None
        turn.status = StreamTurnStatus.COMPLETED
        turn.last_event_id = 2
        turn.terminal_event_id = 2
        await session.commit()

    terminal = _output_ready("job-replay", event_id=2, text="replayed")
    upstream = FakeUpstream([terminal])
    recovery = FakeRecovery()
    finalize_calls: list[tuple[object, ...]] = []

    monkeypatch.setattr(
        conversation_stream.chat_svc,
        "schedule_finalize",
        lambda *args, **kwargs: finalize_calls.append((*args, kwargs)),
    )
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=recovery,
        session_factory=maker,
    )
    try:
        response = await _request(
            app,
            "GET",
            f"/api/v1/conversations/luna/turns/{turn_id}/events",
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.content == terminal
    assert finalize_calls == []
    assert recovery.scheduled == []


@pytest.mark.asyncio
async def test_public_stream_sanitizes_private_fields(
    monkeypatch, maker
):
    await _seed_member_and_character(maker)
    frames = [
        b": keepalive\n\n",
        _accepted(),
        b'id: 2\nevent: sentence\ndata: {"generationJobId":"job-1",'
        b'"turnNo":1,"attempt":1,"seq":0,"segmentId":"segment-1",'
        b'"text":"right","runId":"secret-run"}\n\n',
        _output_ready(event_id=4, text="right"),
    ]
    upstream = FakeUpstream(frames)
    recovery = FakeRecovery()

    async def fake_ensure_run(*args):  # noqa: ARG001
        return "secret-run"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=recovery,
        session_factory=maker,
    )

    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "client-run-filter"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert b"secret-run" not in response.content
    assert b'event: sentence\ndata: {"generationJobId":"job-1","runId"' not in response.content
    assert b'"text":"right"' in response.content
    assert response.content.startswith(b"id: 1\nevent: accepted\n")
    public_accepted = response.content.split(b"\n\n")[0] + b"\n\n"
    accepted_payload = json.loads(
        next(line[6:] for line in public_accepted.splitlines() if line.startswith(b"data: "))
    )
    assert accepted_payload == {
        "generationJobId": "job-1",
        "turnNo": 1,
        "attempt": 1,
        "status": "accepted",
        "executionMode": "inline",
    }
    assert recovery.scheduled == []


@pytest.mark.asyncio
async def test_reconnect_is_authenticated_owner_scoped_and_forwards_safe_cursor(
    monkeypatch, maker
):
    _, turn_id = await _seed_turn(maker, generation_job_id="job-seeded")
    upstream = FakeUpstream([_output_ready("job-seeded", event_id=8)])
    recovery = FakeRecovery()
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=recovery,
        session_factory=maker,
    )
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "false")
    get_settings.cache_clear()

    try:
        response = await _request(
            app,
            "GET",
            f"/api/v1/conversations/luna/turns/{turn_id}/events",
            headers={"Last-Event-ID": "7"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.content == b"".join(upstream.chunks)
    assert upstream.events_calls == [{
        "member_id": 42,
        "run_id": "run-seeded",
        "last_event_id": 7,
    }]
    assert recovery.scheduled == []


@pytest.mark.asyncio
async def test_reconnect_defaults_missing_cursor_to_zero_and_rejects_invalid_cursor(
    monkeypatch, maker
):
    _, turn_id = await _seed_turn(maker)
    upstream = FakeUpstream([])
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=2),
        recovery=FakeRecovery(),
        session_factory=maker,
    )
    try:
        response = await _request(
            app,
            "GET",
            f"/api/v1/conversations/luna/turns/{turn_id}/events",
        )
        invalid = await _request(
            app,
            "GET",
            f"/api/v1/conversations/luna/turns/{turn_id}/events",
            headers={"Last-Event-ID": "-1"},
        )
        non_numeric = await _request(
            app,
            "GET",
            f"/api/v1/conversations/luna/turns/{turn_id}/events",
            headers={"Last-Event-ID": "not-a-number"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert upstream.events_calls == [{
        "member_id": 42,
        "run_id": "run-seeded",
        "last_event_id": 0,
    }]
    assert invalid.status_code == 400
    assert non_numeric.status_code == 400


@pytest.mark.parametrize(
    ("value", "expected"),
    [("0", 0), ("0007", 7), (str(2**63 - 1), 2**63 - 1)],
)
def test_last_event_id_accepts_only_bounded_ascii_decimal(value, expected):
    assert conversation_stream._parse_cursor(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "-1", "+1", " 1", "1 ", "１", "١", str(2**63)],
)
def test_last_event_id_rejects_invalid_negative_unicode_and_overflow(value):
    with pytest.raises(HTTPException) as exc_info:
        conversation_stream._parse_cursor(value)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == {"code": "INVALID_LAST_EVENT_ID"}


def test_last_event_id_rejects_4301_digits_before_integer_conversion():
    with pytest.raises(HTTPException) as exc_info:
        conversation_stream._parse_cursor("9" * 4301)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == {"code": "INVALID_LAST_EVENT_ID"}


@pytest.mark.asyncio
async def test_reconnect_hides_turns_owned_by_another_member_or_character(monkeypatch, maker):
    _, turn_id = await _seed_turn(maker)
    async with maker() as session:
        session.add(Member(id=99, nickname="other"))
        await _seed_character(session, handle="nova", chat_ready=True)
        await session.commit()

    upstream = FakeUpstream([])
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=2),
        recovery=FakeRecovery(),
        session_factory=maker,
        member_id=99,
    )
    try:
        wrong_member = await _request(
            app,
            "GET",
            f"/api/v1/conversations/luna/turns/{turn_id}/events",
        )
        wrong_character = await _request(
            app,
            "GET",
            f"/api/v1/conversations/nova/turns/{turn_id}/events",
        )
    finally:
        get_settings.cache_clear()

    assert wrong_member.status_code == 404
    assert wrong_character.status_code == 404
    assert upstream.events_calls == []


@pytest.mark.asyncio
async def test_upstream_error_preserves_trusted_code_and_safe_headers(monkeypatch, maker):
    await _seed_turn(maker)
    error_body = (
        b'{"detail":{"error":{"code":"GENERATION_IN_PROGRESS",'
        b'"retryable":true}}}'
    )
    upstream = FakeUpstream(
        [error_body],
        status_code=409,
        headers={
            "Content-Type": "application/json",
            "Retry-After": "2",
            "X-Request-Id": "request-1",
            "X-RQC-Internal-Token": "must-not-leak",
        },
    )

    async def fake_ensure_run(*args):  # noqa: ARG001
        return "run-seeded"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=FakeRecovery(),
        session_factory=maker,
    )

    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "client-seeded"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 409
    assert response.headers["content-type"] == "application/json"
    assert response.headers["retry-after"] == "2"
    assert response.headers["x-chat-turn-id"]
    assert "x-rqc-internal-token" not in response.headers
    assert response.json() == {
        "detail": {"code": "GENERATION_IN_PROGRESS", "retryable": True}
    }
    assert upstream.streams[0].closed is True


@pytest.mark.asyncio
async def test_upstream_connect_failure_returns_safe_502_and_releases_capacity(monkeypatch, maker):
    await _seed_member_and_character(maker)
    upstream = FailingUpstream([], error=conversation_stream.ChatStreamUnavailable())
    capacity = StreamCapacity(limit=1)

    async def fake_ensure_run(*args):  # noqa: ARG001
        return "run-1"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=capacity,
        recovery=FakeRecovery(),
        session_factory=maker,
    )

    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "client-seeded"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 502
    assert response.json() == {
        "detail": {"code": "CHAT_STREAM_UNAVAILABLE", "retryable": True}
    }
    assert capacity.active == 0


@pytest.mark.asyncio
async def test_reconnect_temporary_upstream_failure_returns_safe_502_without_body(
    monkeypatch, maker
):
    _, turn_id = await _seed_turn(maker)
    secret_body = b'{"detail":"private upstream failure"}'
    upstream = FakeUpstream(
        [secret_body],
        status_code=503,
        headers={"Content-Type": "application/json"},
    )
    capacity = StreamCapacity(limit=1)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=capacity,
        recovery=FakeRecovery(),
        session_factory=maker,
    )

    try:
        response = await _request(
            app,
            "GET",
            f"/api/v1/conversations/luna/turns/{turn_id}/events",
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 502
    assert response.json() == {
        "detail": {"code": "CHAT_STREAM_UNAVAILABLE", "retryable": True}
    }
    assert b"private upstream failure" not in response.content
    assert capacity.active == 0
    assert upstream.streams[0].closed is True


@pytest.mark.asyncio
async def test_ensure_run_connection_failure_returns_safe_502(monkeypatch, maker):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([])
    capacity = StreamCapacity(limit=1)

    async def failing_ensure_run(*args):  # noqa: ARG001
        raise conversation_stream.ChatStreamUnavailable("chat-svc unavailable")

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", failing_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=capacity,
        recovery=FakeRecovery(),
        session_factory=maker,
    )

    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "client-1"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 502
    assert response.json() == {
        "detail": {"code": "CHAT_STREAM_UNAVAILABLE", "retryable": True}
    }
    assert capacity.active == 0
    assert upstream.message_calls == []


@pytest.mark.asyncio
async def test_ensure_run_failure_does_not_leave_an_unbound_pending_turn(monkeypatch, maker):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([])
    capacity = StreamCapacity(limit=1)

    async def no_run(*args):  # noqa: ARG001
        return None

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", no_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=capacity,
        recovery=FakeRecovery(),
        session_factory=maker,
    )

    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "client-no-pending"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 502
    assert response.json() == {
        "detail": {"code": "CHAT_STREAM_UNAVAILABLE", "retryable": True}
    }
    async with maker() as session:
        pending = await session.scalar(
            select(ChatStreamTurn).where(
                ChatStreamTurn.member_id == 42,
                ChatStreamTurn.client_message_id == "client-no-pending",
            )
        )
    assert pending is None


@pytest.mark.asyncio
async def test_full_capacity_rejects_post_and_get_without_calling_chat_svc(monkeypatch, maker):
    _, turn_id = await _seed_turn(maker)
    upstream = FakeUpstream([])
    capacity = StreamCapacity(limit=1)
    held = await capacity.acquire()
    ensure_calls: list[tuple[object, ...]] = []

    async def fake_ensure_run(*args):
        ensure_calls.append(args)
        return "unexpected"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=capacity,
        recovery=FakeRecovery(),
        session_factory=maker,
    )

    try:
        post = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "client-1"},
        )
        get = await _request(
            app,
            "GET",
            f"/api/v1/conversations/luna/turns/{turn_id}/events",
        )
    finally:
        await held.aclose()
        get_settings.cache_clear()

    assert post.status_code == 503
    assert post.json() == {"detail": {"code": "CHAT_STREAM_CAPACITY_EXCEEDED"}}
    assert post.headers["retry-after"] == "1"
    assert get.status_code == 503
    assert get.json() == {"detail": {"code": "CHAT_STREAM_CAPACITY_EXCEEDED"}}
    assert get.headers["retry-after"] == "1"
    assert ensure_calls == []
    assert upstream.message_calls == []
    assert upstream.events_calls == []


@pytest.mark.asyncio
async def test_non_200_upstream_response_releases_capacity_after_body(monkeypatch, maker):
    await _seed_turn(maker)
    upstream = FakeUpstream(
        [b'{"detail":{"error":{"code":"GENERATION_IN_PROGRESS",'
         b'"retryable":true}}}'],
        status_code=409,
        headers={"Content-Type": "application/json", "Retry-After": "1"},
    )
    capacity = StreamCapacity(limit=1)

    async def fake_ensure_run(*args):  # noqa: ARG001
        return "run-seeded"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=capacity,
        recovery=FakeRecovery(),
        session_factory=maker,
    )
    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "client-seeded"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 409
    assert response.json() == {
        "detail": {"code": "GENERATION_IN_PROGRESS", "retryable": True}
    }
    assert response.headers["retry-after"] == "1"
    assert capacity.active == 0
    assert upstream.streams[0].closed is True


async def _invoke_with_downstream_disconnect(
    response, *, spec_version: str = "2.3", fail_send: bool = False
) -> list[dict[str, object]]:
    sent: list[dict[str, object]] = []
    body_sent = asyncio.Event()

    async def receive():
        await body_sent.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            if fail_send:
                raise OSError("downstream closed")
            body_sent.set()

    await response(
        {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": spec_version},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/",
            "raw_path": b"/",
            "query_string": b"",
            "headers": [],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
        },
        receive,
        send,
    )
    return sent


@pytest.mark.asyncio
async def test_disconnect_schedules_recovery_only_before_terminal_frame(monkeypatch, maker):
    _, turn_id = await _seed_turn(maker)
    accepted = _accepted(mode="worker")
    upstream = FakeUpstream([accepted], stream_type=HangingAfterFirstStream)
    recovery = FakeRecovery()
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=recovery,
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="GET",
        path=f"/api/v1/conversations/luna/turns/{turn_id}/events",
    )
    response = await conversation_stream.stream_events(
        request,
        character_ref="luna",
        turn_id=turn_id,
        member_id=42,
        last_event_id=None,
    )
    try:
        await _invoke_with_downstream_disconnect(response)
    finally:
        get_settings.cache_clear()

    assert recovery.scheduled == [turn_id]
    assert upstream.streams[0].closed is True


@pytest.mark.asyncio
async def test_disconnect_after_terminal_frame_does_not_schedule_recovery(monkeypatch, maker):
    _, turn_id = await _seed_turn(maker, generation_job_id="job-seeded")
    terminal = _output_ready("job-seeded", event_id=2)
    upstream = FakeUpstream([terminal], stream_type=HangingAfterFirstStream)
    recovery = FakeRecovery()

    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=recovery,
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="GET",
        path=f"/api/v1/conversations/luna/turns/{turn_id}/events",
    )
    response = await conversation_stream.stream_events(
        request,
        character_ref="luna",
        turn_id=turn_id,
        member_id=42,
        last_event_id=None,
    )

    try:
        await _invoke_with_downstream_disconnect(response)
    finally:
        get_settings.cache_clear()

    assert recovery.scheduled == []
    assert upstream.streams[0].closed is True


@pytest.mark.asyncio
async def test_asgi_send_failure_schedules_recovery_after_downstream_disconnect(
    monkeypatch, maker
):
    _, turn_id = await _seed_turn(maker)
    accepted = _accepted(mode="worker")
    upstream = FakeUpstream([accepted], stream_type=HangingAfterFirstStream)
    recovery = FakeRecovery()

    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=recovery,
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="GET",
        path=f"/api/v1/conversations/luna/turns/{turn_id}/events",
    )
    response = await conversation_stream.stream_events(
        request,
        character_ref="luna",
        turn_id=turn_id,
        member_id=42,
        last_event_id=None,
    )
    try:
        with pytest.raises(ClientDisconnect):
            await _invoke_with_downstream_disconnect(
                response, spec_version="2.4", fail_send=True
            )
    finally:
        get_settings.cache_clear()

    assert recovery.scheduled == [turn_id]
    assert upstream.streams[0].closed is True


@pytest.mark.asyncio
async def test_persistence_failure_schedules_recovery_without_logging_content(
    monkeypatch, maker, caplog
):
    _, turn_id = await _seed_turn(maker, generation_job_id="job-seeded")
    upstream = FakeUpstream([_failed("job-seeded", event_id=2)])
    recovery = FakeRecovery()
    secrets = (
        "secret-user-message",
        "secret-generated-text",
        "https://private.example/secret",
        "secret-upstream-token",
        "secret-upstream-body",
    )

    async def failing_terminal(session_factory, received_turn_id, frame):  # noqa: ARG001
        raise RuntimeError("database failure with " + " ".join(secrets))

    monkeypatch.setattr(conversation_stream, "persist_terminal", failing_terminal)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=recovery,
        session_factory=maker,
    )
    caplog.set_level("ERROR", logger=conversation_stream.__name__)
    request = _asgi_request(
        app,
        method="GET",
        path=f"/api/v1/conversations/luna/turns/{turn_id}/events",
    )
    response = await conversation_stream.stream_events(
        request,
        character_ref="luna",
        turn_id=turn_id,
        member_id=42,
        last_event_id=None,
    )

    try:
        with pytest.raises(StopAsyncIteration):
            await response.body_iterator.__anext__()
    finally:
        await response.aclose()
        get_settings.cache_clear()

    assert recovery.scheduled == [turn_id]
    records = [
        record
        for record in caplog.records
        if record.getMessage() == "chat stream relay persistence failure"
    ]
    assert len(records) == 1
    assert records[0].exc_info is None
    assert "Traceback" not in caplog.text
    assert all(secret not in caplog.text for secret in secrets)


@pytest.mark.asyncio
async def test_terminal_frame_is_not_relayed_without_durable_persistence(
    monkeypatch, maker
):
    _, turn_id = await _seed_turn(maker, generation_job_id="job-seeded")
    upstream = FakeUpstream([_failed("job-seeded", event_id=2)])
    recovery = FakeRecovery()

    async def nonterminal_persist(session_factory, received_turn_id, frame):  # noqa: ARG001
        return TerminalPersistenceOutcome.REJECTED

    monkeypatch.setattr(conversation_stream, "persist_terminal", nonterminal_persist)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=recovery,
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="GET",
        path=f"/api/v1/conversations/luna/turns/{turn_id}/events",
    )
    response = await conversation_stream.stream_events(
        request,
        character_ref="luna",
        turn_id=turn_id,
        member_id=42,
        last_event_id=None,
    )

    try:
        with pytest.raises(StopAsyncIteration):
            await response.body_iterator.__anext__()
    finally:
        await response.aclose()
        get_settings.cache_clear()

    assert recovery.scheduled == [turn_id]


@pytest.mark.asyncio
async def test_relay_persists_validated_stale_attempt_cursor_without_public_output(
    monkeypatch, maker
):
    _, turn_id = await _seed_turn(maker, generation_job_id="job-current")
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        turn.generation_attempt = 2
        turn.last_event_id = 4
        await db.commit()

    stale = (
        b'id: 9\nevent: sentence\ndata: {"generationJobId":"job-old",'
        b'"turnNo":1,"attempt":1,"seq":0,"segmentId":"old-1",'
        b'"text":"stale"}\n\n'
    )
    upstream = FakeUpstream([stale])
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=FakeRecovery(),
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="GET",
        path=f"/api/v1/conversations/luna/turns/{turn_id}/events",
    )
    response = await conversation_stream.stream_events(
        request,
        character_ref="luna",
        turn_id=turn_id,
        member_id=42,
        last_event_id="4",
    )

    try:
        body = b"".join([chunk async for chunk in response.body_iterator])
    finally:
        await response.aclose()
        get_settings.cache_clear()

    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn is not None
        assert turn.last_event_id == 9
        assert turn.generation_job_id == "job-current"
        assert turn.generation_attempt == 2
        assert turn.status == StreamTurnStatus.STREAMING
    assert body == b""


@pytest.mark.asyncio
async def test_existing_client_message_id_is_found_before_ensure_run(monkeypatch, maker):
    _, turn_id = await _seed_turn(maker, generation_job_id="job-seeded")
    upstream = FakeUpstream([
        _accepted("job-seeded", mode="worker"),
        _failed("job-seeded"),
    ])
    ensure_calls: list[tuple[object, ...]] = []

    async def unexpected_ensure_run(*args):
        ensure_calls.append(args)
        raise AssertionError("existing idempotent turn must not ensure a new run")

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", unexpected_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=FakeRecovery(),
        session_factory=maker,
    )

    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "client-seeded"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.headers["x-chat-turn-id"] == turn_id
    assert ensure_calls == []
    assert upstream.message_calls[0]["run_id"] == "run-seeded"


@pytest.mark.asyncio
async def test_concurrent_same_client_message_id_has_single_run_admission(
    monkeypatch, maker
):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream(
        [
            _accepted(),
            _failed(),
        ]
    )
    ensure_entered = asyncio.Event()
    release_ensure = asyncio.Event()
    ensure_calls = 0

    async def blocked_ensure(*args):  # noqa: ARG001
        nonlocal ensure_calls
        ensure_calls += 1
        ensure_entered.set()
        await release_ensure.wait()
        return "run-single-admission"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", blocked_ensure)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=2),
        recovery=FakeRecovery(),
        session_factory=maker,
    )
    payload = {"message": "hello", "client_message_id": "client-concurrent"}
    first = asyncio.create_task(
        _request(app, "POST", "/api/v1/conversations/luna/messages:stream", json=payload)
    )
    second = None
    try:
        await asyncio.wait_for(ensure_entered.wait(), timeout=1.0)
        second = asyncio.create_task(
            _request(
                app,
                "POST",
                "/api/v1/conversations/luna/messages:stream",
                json=payload,
            )
        )
        duplicate = await asyncio.wait_for(asyncio.shield(second), timeout=1.0)
        assert duplicate.status_code == 409
        assert duplicate.json() == {
            "detail": {"code": "CHAT_STREAM_ADMISSION_IN_PROGRESS"}
        }
        assert duplicate.headers["retry-after"] == "1"
        assert ensure_calls == 1
    finally:
        release_ensure.set()
        await first
        if second is not None:
            await second
        get_settings.cache_clear()

    async with maker() as session:
        turns = list(
            await session.scalars(
                select(ChatStreamTurn).where(
                    ChatStreamTurn.member_id == 42,
                    ChatStreamTurn.client_message_id == "client-concurrent",
                )
            )
        )
    assert len(turns) == 1
    assert turns[0].chat_svc_run_id == "run-single-admission"


@pytest.mark.asyncio
async def test_stale_unbound_admission_is_reclaimed(monkeypatch, maker):
    character = await _seed_member_and_character(maker)
    async with maker() as session:
        context = await resolve_stream_context(
            session, member_id=42, character_ref="luna"
        )
        admitted = await ChatStreamLedger.admit(
            session,
            member_id=42,
            character_id=character.id,
            chatting_room_id=context.chatting_room_id,
            client_message_id="client-stale",
            user_message="hello",
        )
        stale_turn_id = admitted.turn.id
        admitted.turn.updated_at = datetime.now(timezone.utc) - timedelta(minutes=5)
        await session.commit()

    monkeypatch.setenv("CHAT_SVC_TURN_TIMEOUT_SECONDS", "1")
    ensure_calls = 0

    async def ensure_run(*args):  # noqa: ARG001
        nonlocal ensure_calls
        ensure_calls += 1
        return "run-reclaimed"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run)
    upstream = FakeUpstream(
        [
            _accepted(),
            _failed(),
        ]
    )
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=FakeRecovery(),
        session_factory=maker,
    )
    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "client-stale"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.headers["x-chat-turn-id"] != stale_turn_id
    assert ensure_calls == 1
    async with maker() as session:
        turns = list(
            await session.scalars(
                select(ChatStreamTurn).where(
                    ChatStreamTurn.member_id == 42,
                    ChatStreamTurn.client_message_id == "client-stale",
                )
            )
        )
    assert len(turns) == 1
    assert turns[0].chat_svc_run_id == "run-reclaimed"


@pytest.mark.asyncio
async def test_stream_lifecycle_logs_operational_fields_without_content(monkeypatch, maker, caplog):
    await _seed_member_and_character(maker)
    secret_message = "do-not-log-message"
    secret_run = "run-operational"
    private_url = "https://private.example/runs/run-operational"
    private_token = "private-upstream-token"
    accepted = _accepted()
    terminal = (
        b'id: 2\nevent: output_ready\ndata: {"generationJobId":"job-1",'
        b'"turnNo":1,"attempt":1,"segments":['
        b'{"segmentId":"segment-1","text":"do-not-log-body"}],'
        + f'"providerUrl":"{private_url}","internalToken":"{private_token}"'.encode()
        + b'}\n\n'
    )
    upstream = FakeUpstream([accepted, terminal])

    async def fake_ensure_run(*args):  # noqa: ARG001
        return secret_run

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=FakeRecovery(),
        session_factory=maker,
    )
    caplog.set_level("INFO", logger=conversation_stream.__name__)

    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": secret_message, "client_message_id": "client-log"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    messages = "\n".join(record.getMessage() for record in caplog.records)
    assert "chat stream admission" in messages
    assert "chat stream terminal" in messages
    assert secret_message not in messages
    assert "do-not-log-body" not in messages
    assert private_url not in messages
    assert private_token not in messages
    assert private_url.encode() not in response.content
    assert private_token.encode() not in response.content


@pytest.mark.asyncio
async def test_stream_response_has_no_database_session_open_before_or_during_relay(
    monkeypatch, maker
):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([_accepted()])
    tracker = TrackingFactory(maker)

    async def fake_ensure_run(*args):  # noqa: ARG001
        return "run-1"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=FakeRecovery(),
        session_factory=tracker,
    )
    request = _asgi_request(
        app,
        method="POST",
        path="/api/v1/conversations/luna/messages:stream",
    )

    response = await conversation_stream.stream_message(
        request,
        character_ref="luna",
        body=ChatStreamRequest(message="hello", client_message_id="client-1"),
        member_id=42,
    )
    assert tracker.total_sessions == 4
    assert tracker.open_sessions == 0

    try:
        await response.body_iterator.__anext__()
    except StopAsyncIteration:  # pragma: no cover
        pytest.fail("stream ended without a frame")
    finally:
        await response.aclose()
        get_settings.cache_clear()

    assert tracker.open_sessions == 0


@pytest.mark.asyncio
async def test_reconnect_closes_ownership_session_before_relay(monkeypatch, maker):
    _, turn_id = await _seed_turn(maker, generation_job_id="job-seeded")
    upstream = FakeUpstream([_output_ready("job-seeded", event_id=2)])
    tracker = TrackingFactory(maker)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=FakeRecovery(),
        session_factory=tracker,
    )
    request = _asgi_request(
        app,
        method="GET",
        path=f"/api/v1/conversations/luna/turns/{turn_id}/events",
    )

    response = await conversation_stream.stream_events(
        request,
        character_ref="luna",
        turn_id=turn_id,
        member_id=42,
        last_event_id=None,
    )
    assert tracker.total_sessions == 1
    assert tracker.open_sessions == 0

    try:
        await response.body_iterator.__anext__()
    except StopAsyncIteration:  # pragma: no cover
        pytest.fail("stream ended without a frame")
    finally:
        await response.aclose()
        get_settings.cache_clear()

    assert tracker.open_sessions == 0


@pytest.mark.asyncio
async def test_pre_response_cleanup_releases_capacity_and_preserves_original_error(
    monkeypatch, maker
):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([_accepted()])
    capacity = StreamCapacity(limit=1)

    async def fake_ensure_run(*args):  # noqa: ARG001
        return "run-1"

    async def failing_close(self):  # noqa: ARG001
        raise RuntimeError("upstream close failed")

    def raise_original_error(*args, **kwargs):  # noqa: ARG001
        raise HTTPException(
            status_code=502,
            detail={"code": "CHAT_STREAM_UNAVAILABLE"},
        )

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    monkeypatch.setattr(ManagedUpstream, "aclose", failing_close)
    monkeypatch.setattr(conversation_stream, "_managed_response", raise_original_error)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=capacity,
        recovery=FakeRecovery(),
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="POST",
        path="/api/v1/conversations/luna/messages:stream",
    )

    try:
        with pytest.raises(HTTPException) as exc_info:
            await conversation_stream.stream_message(
                request,
                character_ref="luna",
                body=ChatStreamRequest(message="hello", client_message_id="client-1"),
                member_id=42,
            )
    finally:
        get_settings.cache_clear()

    assert exc_info.value.status_code == 502
    assert exc_info.value.detail == {"code": "CHAT_STREAM_UNAVAILABLE"}
    assert capacity.active == 0


@pytest.mark.asyncio
async def test_reusing_client_message_id_with_different_message_returns_409(monkeypatch, maker):
    await _seed_turn(maker)
    upstream = FakeUpstream([])

    async def fake_ensure_run(*args):  # noqa: ARG001
        return "run-seeded"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        recovery=FakeRecovery(),
        session_factory=maker,
    )

    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "different", "client_message_id": "client-seeded"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "CLIENT_MESSAGE_ID_REUSED"}}
    assert upstream.message_calls == []


@pytest.mark.asyncio
async def test_failed_upstream_open_releases_slot_for_idempotent_retry(monkeypatch, maker):
    await _seed_member_and_character(maker)
    upstream = FlakyUpstream(
        [_accepted(), _output_ready()]
    )
    capacity = StreamCapacity(limit=1)

    async def fake_ensure_run(*args):  # noqa: ARG001
        return "run-1"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=capacity,
        recovery=FakeRecovery(),
        session_factory=maker,
    )

    try:
        first = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "client-retry"},
        )
        second = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "client-retry"},
        )
    finally:
        get_settings.cache_clear()

    assert first.status_code == 502
    assert second.status_code == 200
    assert capacity.active == 0
    assert upstream.attempts == 2


@pytest.mark.asyncio
async def test_post_rejects_missing_and_non_delegated_characters_before_upstream(
    monkeypatch, maker
):
    await _seed_member_and_character(maker, delegated=False)
    upstream = FakeUpstream([])
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=2),
        recovery=FakeRecovery(),
        session_factory=maker,
    )

    try:
        unavailable = await _request(
            app,
            "POST",
            "/api/v1/conversations/local/messages:stream",
            json={"message": "hello", "client_message_id": "client-1"},
        )
        missing = await _request(
            app,
            "POST",
            "/api/v1/conversations/missing/messages:stream",
            json={"message": "hello", "client_message_id": "client-2"},
        )
    finally:
        get_settings.cache_clear()

    assert unavailable.status_code == 409
    assert unavailable.json() == {"detail": {"code": "CHAT_STREAM_NOT_AVAILABLE"}}
    assert missing.status_code == 404
    assert upstream.message_calls == []


@pytest.mark.asyncio
async def test_cors_exposes_public_turn_id_and_allows_reconnect_cursor(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    try:
        with TestClient(app, base_url="http://localhost") as client:
            preflight = client.options(
                "/api/v1/conversations/luna/turns/turn-1/events",
                headers={
                    "Origin": "http://localhost:3000",
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "last-event-id",
                },
            )
        response = await _request(
            app,
            "GET",
            "/api/v1/conversations/luna/turns/turn-1/events",
            headers={"Origin": "http://localhost:3000"},
        )
    finally:
        get_settings.cache_clear()

    assert preflight.status_code == 200
    assert response.status_code == 401
    assert response.headers["access-control-expose-headers"] == (
        "X-Request-Id, X-Chat-Turn-Id"
    )
    assert "last-event-id" in preflight.headers["access-control-allow-headers"].lower()
