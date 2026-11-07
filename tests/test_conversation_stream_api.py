from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import time

import httpx
import pytest
from app.errors import DomainError
from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles
from sqlalchemy import BigInteger, select
from starlette.requests import ClientDisconnect

import app.models  # noqa: F401
from app.api.routes.conversation_stream import get_stream_member_id
from app.api.schemas.chat_stream import ChatStreamRequest
from app.db.base import Base
from app.models.character.character import Character
from app.models.character.character_stage import CharacterStage
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.services.chat_stream.context import ChatStreamNotAvailable, resolve_stream_context
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.types import StreamTurnStatus
from app.services.chat_stream.upstream import ManagedUpstream
from app.api.routes import conversation_stream
from app.main import create_app
from tests.chat_clients import stub_clients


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
    # `chat_ready` 는 이제 편성이 아니라 플래그다(ADR-0017). 챕터 행은 표시용으로만
    # 남으므로 켤 때만 같이 넣는다 — 게이트는 행을 보지 않는다.
    character = Character(
        name="캐릭터",
        handle=handle,
        chat_enabled=chat_ready,
    )
    if chat_ready:
        character.stages.extend(
            CharacterStage(mode="MISSION" if number <= 3 else "FREE_CHAT", entry_relationship_stage={1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}.get(number, "DATING"), title=f"{number}장", goal=f"{number}장 목표", turn_limit=15 if number <= 3 else None, chat_content_revision=f"chapter-{number}-v1", synced_at=datetime.now(timezone.utc), stage_no=number)
            for number in (1, 2, 3, 4)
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


class HangingAfterAllStream(BytesStream):
    """모든 청크를 흘린 뒤 연결을 붙들고 있는다 — 종단 뒤 유예 창을 재는 데 쓴다."""

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk
        await asyncio.Event().wait()


class DelayedTailStream(BytesStream):
    """마지막 청크만 잠시 뒤에 보낸다 — 종단 뒤 늦게 오는 칩을 흉내낸다."""

    def __init__(self, chunks: list[bytes], *, delay: float = 0.05):
        super().__init__(chunks)
        self.delay = delay

    async def __aiter__(self):
        for index, chunk in enumerate(self.chunks):
            if index == len(self.chunks) - 1:
                await asyncio.sleep(self.delay)
            yield chunk


class BlockingBeforeAcceptedStream(BytesStream):
    async def __aiter__(self):
        await asyncio.Event().wait()
        yield b""  # pragma: no cover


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


def _assessment_ready(
    job_id: str = "job-1",
    *,
    event_id: int = 3,
    run_id: str = "run-seeded",
    turn_no: int = 1,
    score: int = 42,
    target: int = 60,
) -> bytes:
    """칩 프레임. chat-svc 계약대로 attempt 를 싣지 않는다."""
    return (
        f'id: {event_id}\nevent: assessment_ready\ndata: {{"generationJobId":"{job_id}",'
        f'"runId":"{run_id}","turnNo":{turn_no},'
        f'"affinity":{{"score":{score},"target":{target}}}}}\n\n'
    ).encode()


def _opening_output_ready(
    job_id: str = "job-opening", *, event_id: int = 1, text: str = "opening"
) -> bytes:
    """저작 첫 마디의 종단. run 단위 재생은 언제나 이 프레임부터 흘린다."""
    return (
        f'id: {event_id}\nevent: output_ready\ndata: {{"generationJobId":"{job_id}",'
        f'"turnNo":0,"attempt":1,"segments":['
        f'{{"segmentId":"segment-0","text":"{text}"}}]}}\n\n'
    ).encode()


def _relayed_chip(
    job_id: str = "job-1",
    *,
    event_id: int = 3,
    attempt: int = 1,
    turn_no: int = 1,
    score: int = 42,
    target: int = 60,
) -> bytes:
    """정규화를 지난 칩의 공개 바이트. 중계 키(runId)는 빠지고 attempt 자리는 지킨다."""
    return (
        f'id: {event_id}\nevent: assessment_ready\ndata: {{"generationJobId":"{job_id}",'
        f'"turnNo":{turn_no},"attempt":{attempt},'
        f'"affinity":{{"score":{score},"target":{target}}}}}\n\n'
    ).encode()


def _finite_generation(
    *,
    run_id,
    client_message_id,
    job_id="job-1",
    mode="inline",
    attempt=1,
    user_message="hello",
    turn_no=1,
    retryable=True,
    code="TEMP",
    ready=False,
):
    return {
        "runId": run_id,
        "clientMessageId": client_message_id,
        "userMessage": user_message,
        "generationJobId": job_id,
        "executionMode": mode,
        "attempt": attempt,
        "turnNo": turn_no,
        "status": "ready" if ready else "failed",
        "terminal": {
            "eventId": 2,
            "eventType": "output_ready" if ready else "failed",
            "occurredAt": "2026-09-09T00:00:00Z",
            "data": {"segments": [{"segmentId": "segment-1", "text": "hello"}]}
            if ready
            else {"errorCode": code, "retryable": retryable},
        },
    }


def _stub_ready_result(monkeypatch, *, job_id="job-1", mode="inline", event_id=2):
    async def result(chat, member_id, run_id, client_message_id):
        body = _finite_generation(run_id=run_id, client_message_id=client_message_id,
                                  job_id=job_id, mode=mode, ready=True)
        body["terminal"]["eventId"] = event_id
        return 200, body
    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", result)


async def _missing_generation(*args):
    return 404, {}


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
        self.closed = False
        self.owner.open_sessions += 1
        self.owner.total_sessions += 1

    def __getattr__(self, name):
        return getattr(self.context, name)

    def _closed(self):
        if not self.closed:
            self.closed = True
            self.owner.open_sessions -= 1

    async def __aenter__(self):
        await self.context.__aenter__()
        return self

    async def __aexit__(self, *args):
        try:
            return await self.context.__aexit__(*args)
        finally:
            self._closed()

    async def close(self):
        try:
            await self.context.close()
        finally:
            self._closed()

    async def invalidate(self):
        try:
            await self.context.invalidate()
        finally:
            self._closed()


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


@pytest.fixture(params=[False, True], ids=["legacy-relay", "bounded-relay"])
async def maker(monkeypatch, request):
    if request.param:
        import sys
        from functools import partial
        from app.services.chat_stream.relay_observer import RelayLimits
        monkeypatch.setattr(sys.modules[__name__], "StreamCapacity", partial(
            StreamCapacity, relay_limits=RelayLimits(),
        ))
    from tests.finalization_helpers import stub_run_identity
    stub_run_identity(monkeypatch)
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


async def _seed_completed_turn(
    maker: async_sessionmaker[AsyncSession],
    *,
    job_id: str = "job-seeded",
    event_id: int = 2,
) -> str:
    """종단까지 끝난 턴. 재생 스트림은 이 턴의 종단을 그대로 흘린다."""
    _, turn_id = await _seed_turn(maker, generation_job_id=job_id)
    async with maker() as session:
        turn = await session.get(ChatStreamTurn, turn_id)
        assert turn is not None
        turn.status = StreamTurnStatus.COMPLETED
        turn.last_event_id = event_id
        turn.terminal_event_id = event_id
        await session.commit()
    return turn_id


def _stream_app(
    monkeypatch, *, upstream, capacity, session_factory=None, member_id=42
):
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    app.state.clients = stub_clients(chat_stream=upstream)
    app.state.chat_stream_capacity = capacity
    app.dependency_overrides[get_stream_member_id] = lambda: member_id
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
    app.state.clients = stub_clients()
    app.dependency_overrides[get_stream_member_id] = lambda: 42
    try:
        for payload, field, secret in cases:
            response = await _request(
                app,
                "POST",
                "/api/v1/conversations/luna/messages:stream",
                json=payload,
            )
            assert response.status_code == 422
            assert response.json()["detail"] == [
                    {
                        "type": "string_type",
                        "loc": ["body", field],
                    }
                ]
            assert secret not in response.text
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_disabled_post_is_hidden_before_any_stream_resource_lookup(monkeypatch):
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "false")
    from app.config import get_settings

    get_settings.cache_clear()
    app = create_app()
    app.state.clients = stub_clients()
    app.dependency_overrides[get_stream_member_id] = lambda: 42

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

    with pytest.raises(DomainError) as missing:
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
    _stub_ready_result(monkeypatch)
    upstream = FakeUpstream(upstream_frames, headers={
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "X-Request-Id": "request-1",
    })

    async def fake_ensure_run(chat, member_id, character_id, character_uid):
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
        "target_attempt": 1,
        "observation": None,
    }]
    assert upstream.streams[0].closed is True






@pytest.mark.asyncio
async def test_disconnect_before_accepted_closes_upstream_without_recovery(
    monkeypatch, maker
):
    await _seed_member_and_character(maker)
    waiting_for_accepted = asyncio.Event()
    disconnect = asyncio.Event()
    recovery_calls = []

    class WaitingBeforeAcceptedStream(BlockingBeforeAcceptedStream):
        async def __aiter__(self):
            waiting_for_accepted.set()
            async for chunk in super().__aiter__():
                yield chunk

    upstream = FakeUpstream([], stream_type=WaitingBeforeAcceptedStream)
    capacity = StreamCapacity(limit=1)

    async def ensure_run(*args):  # noqa: ARG001
        return "run-preaccepted-disconnect"

    async def receive():
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def reconcile(*args, **kwargs):
        recovery_calls.append((args, kwargs))
        return True

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run)
    monkeypatch.setattr(conversation_stream, "reconcile_turns", reconcile)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=capacity,
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="POST",
        path="/api/v1/conversations/luna/messages:stream",
        receive=receive,
    )
    task = asyncio.create_task(conversation_stream.stream_message(
        request,
        clients=request.app.state.clients,
        character_ref="luna",
        body=ChatStreamRequest(
            message="hello",
            client_message_id="preaccepted-disconnect",
        ),
        member_id=42,
    ))
    try:
        # Bound setup separately so the disconnect deadline cannot cancel a
        # SQLite admission query and replace its in-memory database.
        await asyncio.wait_for(waiting_for_accepted.wait(), timeout=5)
        disconnect.set()
        # 0.5초는 CI 병렬 실행(-n logical)에서 끊김 뒤 정리(세션 반납 등)가 늦을 때 모자라 반복해서
        # TimeoutError 로 떨어졌다(2026-11-06 main 에서 연속 3회). 끊김이 전파되는지만 보면 되므로 넉넉히 둔다.
        with pytest.raises(ClientDisconnect):
            await asyncio.wait_for(task, timeout=5)
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        get_settings.cache_clear()

    assert len(upstream.streams) == 1
    assert upstream.streams[0].closed is True
    assert capacity.active == 0
    assert recovery_calls == []


@pytest.mark.asyncio
async def test_disconnect_racing_with_accepted_closes_upstream_and_releases_capacity(
    monkeypatch, maker
):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([])
    capacity = StreamCapacity(limit=1)

    async def ensure_run(*args):  # noqa: ARG001
        return "run-accepted-race"

    async def accepted_preparation(
        managed, *, max_frame_bytes, relay_state  # noqa: ARG001
    ):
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
                clients=request.app.state.clients,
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
    assert turn_id is not None
    assert upstream.streams[0].closed is True
    assert capacity.active == 0


@pytest.mark.asyncio
async def test_admission_enqueues_finalization_before_terminal_reconciliation(
    monkeypatch, maker
):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([_accepted(), _output_ready(event_id=2)])

    async def ensure_run(*args):  # noqa: ARG001
        return "run-finalize"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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
    # The accepted run is recoverable even if the finite terminal lookup below
    # the relay is transiently unavailable.
    from app.models import ChatRunFinalization

    async with maker() as db:
        jobs = list(await db.scalars(select(ChatRunFinalization)))
    assert len(jobs) == 1
    assert jobs[0].state == "pending"
    # Predispatch registration and the newly observed accepted attempt each
    # wake recovery; duplicate accepted replays do not add another version.
    assert jobs[0].request_version == 2
    assert jobs[0].requested_turn_no == 1


@pytest.mark.asyncio
async def test_relay_terminal_reconciles_reference_metadata_from_finite_source(
    monkeypatch, maker
):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([_accepted(), _output_ready(event_id=2, text="reply")])

    async def ensure_run(*args):  # noqa: ARG001
        return "run-source"

    async def generation_result(chat, member_id, run_id, client_message_id):
        assert (member_id, run_id, client_message_id) == (
            42,
            "run-source",
            "source-1",
        )
        return 200, {
            "runId": "run-source",
            "clientMessageId": "source-1",
            "generationJobId": "job-1",
            "turnNo": 1,
            "attempt": 1,
            "executionMode": "inline",
            "status": "ready",
            "userMessage": "hello",
            "terminal": {
                "eventId": 2,
                "eventType": "output_ready",
                "occurredAt": "2026-09-04T09:30:00Z",
                "data": {
                    "turnNo": 1,
                    "segments": [{"segmentId": "segment-1", "text": "reply"}],
                },
            },
        }

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run)
    monkeypatch.setattr(
        conversation_stream.chat_svc, "generation_result", generation_result
    )
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        session_factory=maker,
    )
    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "source-1"},
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    async with maker() as db:
        turn = await db.scalar(
            select(ChatStreamTurn).where(
                ChatStreamTurn.client_message_id == "source-1"
            )
        )
        rows = list(
            await db.scalars(
                select(ChattingHistory)
                .where(ChattingHistory.chat_stream_turn_id == turn.id)
                .order_by(ChattingHistory.chat_segment_index)
            )
        )
    assert turn.status == StreamTurnStatus.COMPLETED
    assert [(row.sender_type, row.content) for row in rows] == [
        ("user", None),
        ("character", None),
    ]
    source_time = rows[1].occurred_at
    if source_time.tzinfo is None:
        source_time = source_time.replace(tzinfo=timezone.utc)
    assert source_time == datetime(2026, 9, 4, 9, 30, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_retryable_failure_is_marked_pending_before_retry_dispatch_and_recovers(
    monkeypatch, maker
):
    _, turn_id = await _seed_turn(maker, generation_job_id="job-1")
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.status = StreamTurnStatus.FAILED
        turn.last_event_id = 2
        turn.terminal_event_id = 2
        turn.failure_code = "TEMP"
        turn.failure_retryable = True
        await db.commit()

    requested_runs: list[str] = []

    async def request_run(db, *, run_id, **kwargs):  # noqa: ARG001
        requested_runs.append(run_id)

    async def generation_result(chat, member_id, run_id, client_message_id):
        assert (member_id, run_id, client_message_id) == (
            42,
            "run-seeded",
            "client-seeded",
        )
        return 200, {
            "runId": "run-seeded",
            "clientMessageId": "client-seeded",
            "generationJobId": "job-2",
            "turnNo": 1,
            "attempt": 2,
            "executionMode": "worker",
            "status": "ready",
            "userMessage": "hello",
            "terminal": {
                "eventId": 4,
                "eventType": "output_ready",
                "occurredAt": "2026-09-04T09:31:00Z",
                "data": {
                    "turnNo": 1,
                    "segments": [{"segmentId": "s-2", "text": "recovered"}],
                },
            },
        }

    monkeypatch.setattr(conversation_stream.finalization, "request_run", request_run)
    monkeypatch.setattr(
        conversation_stream.chat_svc, "generation_result", generation_result
    )
    upstream = FakeUpstream(
        [
            _accepted("job-2", event_id=3, mode="worker", attempt=2),
            _output_ready("job-2", event_id=4, attempt=2, text="recovered"),
        ]
    )
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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
    assert requested_runs == ["run-seeded"]
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        rows = list(
            await db.scalars(
                select(ChattingHistory).where(
                    ChattingHistory.chat_stream_turn_id == turn_id
                )
            )
        )
    assert turn.status == StreamTurnStatus.COMPLETED
    assert turn.generation_attempt == 2
    assert len(rows) == 2


@pytest.mark.asyncio
async def test_superseded_retry_restores_confirmed_previous_failure(
    monkeypatch, maker
):
    _, turn_id = await _seed_turn(maker, generation_job_id="job-1")
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.status = StreamTurnStatus.FAILED
        turn.last_event_id = 2
        turn.terminal_event_id = 2
        turn.failure_code = "TEMP"
        turn.failure_retryable = True
        await db.commit()

    async def request_run(db, *, run_id, **kwargs):  # noqa: ARG001
        return None

    generation_reads = 0

    async def generation_result(chat, member_id, run_id, client_message_id):  # noqa: ARG001
        nonlocal generation_reads
        generation_reads += 1
        return 200, _finite_generation(run_id=run_id, client_message_id=client_message_id, mode="worker")

    monkeypatch.setattr(conversation_stream.finalization, "request_run", request_run)
    monkeypatch.setattr(
        conversation_stream.chat_svc, "generation_result", generation_result
    )
    upstream = FakeUpstream(
        [
            b'{"detail":{"error":{"code":"TURN_SUPERSEDED",'
            b'"retryable":false}}}'
        ],
        status_code=409,
        headers={"Content-Type": "application/json"},
    )
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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
    assert response.json()["detail"] == {"code": "TURN_SUPERSEDED", "retryable": False}
    assert generation_reads == 1
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
    assert turn.status == StreamTurnStatus.FAILED
    assert turn.failure_code == "TEMP"


@pytest.mark.asyncio
async def test_replayed_output_ready_is_relayed_without_enqueuing_finalization(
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

    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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
    from app.models import ChatRunFinalization

    async with maker() as db:
        jobs = list(await db.scalars(select(ChatRunFinalization)))
    assert all(job.state == "idle" and job.request_version == 0 for job in jobs)


@pytest.mark.asyncio
async def test_relay_forwards_the_chip_that_follows_the_terminal_frame(monkeypatch, maker):
    """종단 뒤에 오는 칩은 잘리지 않는다.

    chat-svc 계약은 칩이 output_ready 뒤에도 올 수 있다고 적는다. 예전에는 종단에서
    곧바로 닫아 그 프레임이 사라졌다. 종단을 흘린 뒤 유예 동안 더 읽고, 칩을 만나면
    그 자리에서 닫는다.
    """
    turn_id = await _seed_completed_turn(maker)
    terminal = _output_ready("job-seeded", event_id=2, text="reply")
    upstream = FakeUpstream([terminal, _assessment_ready("job-seeded", event_id=3)])
    monkeypatch.setenv("CHAT_STREAM_ASSESSMENT_GRACE_SECONDS", "0.5")
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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
    # 칩은 정규화를 지나 공개 바이트로 흐른다 — 중계 전용 키(runId)는 빠진다.
    assert response.content == terminal + _relayed_chip("job-seeded", event_id=3)


@pytest.mark.asyncio
async def test_relay_waits_out_the_grace_for_a_chip_that_arrives_late(monkeypatch, maker):
    """칩이 종단보다 늦게 오는 경우에도 유예 안이면 도달한다."""
    turn_id = await _seed_completed_turn(maker)
    terminal = _output_ready("job-seeded", event_id=2, text="reply")
    chip = _assessment_ready("job-seeded", event_id=3)
    upstream = FakeUpstream([terminal, chip], stream_type=DelayedTailStream)
    monkeypatch.setenv("CHAT_STREAM_ASSESSMENT_GRACE_SECONDS", "1")
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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
    assert response.content == terminal + _relayed_chip("job-seeded", event_id=3)


@pytest.mark.asyncio
async def test_relaying_the_chip_does_not_write_the_ledger(monkeypatch, maker):
    """칩 프레임은 그대로 흐르지만 GET 중계는 원장에 쓰지 않는다.

    칩 원장 반영은 이제 서버 인박스 경로(RunEventV1 ASSESSMENT_READY →
    apply_run_event → apply_turn_chip)가 담당한다. GET 중계는 apply_turn_chip 을
    호출하지 않고 칩을 앱까지 흘리기만 한다.
    """
    turn_id = await _seed_completed_turn(maker)
    terminal = _output_ready("job-seeded", event_id=2, text="reply")
    upstream = FakeUpstream(
        [terminal, _assessment_ready("job-seeded", event_id=3, turn_no=1, score=42)]
    )
    apply_calls = []

    async def _record_apply(*args, **kwargs):
        apply_calls.append((args, kwargs))

    monkeypatch.setattr(
        "app.services.character.affinity_ledger.apply_turn_chip", _record_apply
    )
    monkeypatch.setenv("CHAT_STREAM_ASSESSMENT_GRACE_SECONDS", "0.5")
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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
    assert response.content == terminal + _relayed_chip("job-seeded", event_id=3)
    assert apply_calls == []

    async with maker() as db:
        row = await db.scalar(
            select(MemberCharacter).where(MemberCharacter.member_id == 42)
        )
    assert row is not None
    assert row.affinity_score == 0
    assert row.affinity_last_turn is None


@pytest.mark.asyncio
async def test_replay_skips_frames_of_other_turns(monkeypatch, maker):
    """run 단위 재생이 흘리는 남의 턴 프레임은 이 턴의 것만 남기고 건너뛴다.

    재생 업스트림은 run 전체를 처음부터 흘리므로 첫 프레임이 오프닝(turnNo=0)이다.
    이 턴은 message 턴이라 계약 검사가 turnNo 0 을 거부하고, 그 예외가 연결을 닫아
    칩까지 사라진다. 이 턴의 번호를 알면 그 프레임을 건너뛰어야 한다.
    """
    turn_id = await _seed_completed_turn(maker)
    async with maker() as session:
        turn = await session.get(ChatStreamTurn, turn_id)
        assert turn is not None
        turn.committed_turn_no = 1
        await session.commit()

    opening = _opening_output_ready("job-opening", event_id=1)
    terminal = _output_ready("job-seeded", event_id=2, text="reply")
    upstream = FakeUpstream(
        [opening, terminal, _assessment_ready("job-seeded", event_id=3)]
    )
    monkeypatch.setenv("CHAT_STREAM_ASSESSMENT_GRACE_SECONDS", "0.5")
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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
    # 오프닝 프레임은 사라지고 이 턴의 종단과 칩만 흐른다.
    assert response.content == terminal + _relayed_chip("job-seeded", event_id=3)


@pytest.mark.asyncio
async def test_late_chip_relay_does_not_write_the_ledger(monkeypatch, maker):
    """유예로 늦게 흘린 칩도 중계만 하고 원장에 쓰지 않는다."""
    turn_id = await _seed_completed_turn(maker)
    terminal = _output_ready("job-seeded", event_id=2, text="reply")
    chip = _assessment_ready("job-seeded", event_id=3)

    apply_calls = []

    async def _record_apply(*args, **kwargs):
        apply_calls.append((args, kwargs))

    monkeypatch.setattr(
        "app.services.character.affinity_ledger.apply_turn_chip", _record_apply
    )
    upstream = FakeUpstream([terminal, chip], stream_type=DelayedTailStream)
    monkeypatch.setenv("CHAT_STREAM_ASSESSMENT_GRACE_SECONDS", "0.5")
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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
    assert response.content == terminal + _relayed_chip("job-seeded", event_id=3)
    assert apply_calls == []

    async with maker() as db:
        row = await db.scalar(
            select(MemberCharacter).where(MemberCharacter.member_id == 42)
        )
    assert row is not None
    assert row.affinity_score == 0
    assert row.affinity_last_turn is None


@pytest.mark.asyncio
async def test_relay_closes_when_the_grace_expires_without_a_chip(monkeypatch, maker):
    """유예가 지나면 닫는다. 업스트림이 계속 붙들고 있어도 여기서 끊는다."""
    turn_id = await _seed_completed_turn(maker)
    terminal = _output_ready("job-seeded", event_id=2, text="reply")
    upstream = FakeUpstream([terminal], stream_type=HangingAfterAllStream)
    monkeypatch.setenv("CHAT_STREAM_ASSESSMENT_GRACE_SECONDS", "0.1")
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        session_factory=maker,
    )
    started = time.monotonic()
    try:
        # 업스트림은 영원히 붙들리므로, 응답이 끝난다는 것 자체가 유예가 닫았다는 증거다.
        async with asyncio.timeout(10):
            response = await _request(
                app,
                "GET",
                f"/api/v1/conversations/luna/turns/{turn_id}/events",
            )
    finally:
        get_settings.cache_clear()
    elapsed = time.monotonic() - started

    assert response.status_code == 200
    assert response.content == terminal
    assert elapsed < 5


@pytest.mark.asyncio
async def test_relay_cuts_a_non_chip_event_after_the_terminal(monkeypatch, maker):
    """유예는 칩에만 적용한다. 종단 뒤 다른 업무 이벤트는 예전처럼 계약 위반이다."""
    turn_id = await _seed_completed_turn(maker)
    terminal = _output_ready("job-seeded", event_id=2, text="reply")
    late_sentence = (
        b'id: 3\nevent: sentence\ndata: {"generationJobId":"job-seeded",'
        b'"turnNo":1,"attempt":1,"seq":0,"segmentId":"segment-1","text":"late"}\n\n'
    )
    upstream = FakeUpstream([terminal, late_sentence])
    monkeypatch.setenv("CHAT_STREAM_ASSESSMENT_GRACE_SECONDS", "1")
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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
    assert b"sentence" not in response.content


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

    async def fake_ensure_run(*args):  # noqa: ARG001
        return "secret-run"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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


@pytest.mark.asyncio
async def test_reconnect_is_authenticated_owner_scoped_and_forwards_safe_cursor(
    monkeypatch, maker
):
    _, turn_id = await _seed_turn(maker, generation_job_id="job-seeded")
    _stub_ready_result(monkeypatch, job_id="job-seeded", mode="worker", event_id=8)
    upstream = FakeUpstream([_output_ready("job-seeded", event_id=8)])
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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
    with pytest.raises(DomainError) as exc_info:
        conversation_stream._parse_cursor(value)

    assert exc_info.value.status_code == 400
    assert exc_info.value.detail == {"code": "INVALID_LAST_EVENT_ID"}


def test_last_event_id_rejects_4301_digits_before_integer_conversion():
    with pytest.raises(DomainError) as exc_info:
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
@pytest.mark.parametrize("code,upstream_status", [
    ("GENERATION_IN_PROGRESS", 409),
    ("ASSESSMENT_BACKLOG", 409),
    ("ASSESSMENT_CAPACITY_EXCEEDED", 503),
])
async def test_upstream_error_preserves_trusted_code_and_safe_headers(monkeypatch, maker, code, upstream_status):
    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", _missing_generation)
    await _seed_turn(maker)
    error_body = json.dumps({"detail": {"error": {"code": code, "retryable": True}}}).encode()
    upstream = FakeUpstream(
        [error_body],
        status_code=upstream_status,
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

    assert response.status_code == upstream_status
    assert response.headers["content-type"] == "application/json"
    assert response.headers["retry-after"] == "2"
    assert response.headers["x-chat-turn-id"]
    assert "x-rqc-internal-token" not in response.headers
    assert response.json()["detail"] == {"code": code, "retryable": True}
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
    assert response.json()["detail"] == {"code": "CHAT_STREAM_UNAVAILABLE", "retryable": True}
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
    assert response.json()["detail"] == {"code": "CHAT_STREAM_UNAVAILABLE", "retryable": True}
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
    assert response.json()["detail"] == {"code": "CHAT_STREAM_UNAVAILABLE", "retryable": True}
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
    assert response.json()["detail"] == {"code": "CHAT_STREAM_UNAVAILABLE", "retryable": True}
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
        opening = await _request(
            app, "POST", "/api/v1/conversations/luna/opening:stream", json={},
        )
    finally:
        await held.aclose()
        get_settings.cache_clear()

    for response in (post, get, opening):
        assert response.status_code == 503
        assert response.json()["detail"] == {
            "code": "CHAT_STREAM_CAPACITY_EXCEEDED", "retryable": True,
        }
        assert response.headers["retry-after"] == "1"
    assert capacity.active == 0
    assert ensure_calls == []
    assert upstream.message_calls == []
    assert upstream.events_calls == []


@pytest.mark.asyncio
async def test_binding_wait_admits_past_the_old_quota_and_releases_owner_on_cancellation(
    monkeypatch, maker
):
    await _seed_member_and_character(maker)
    entered = asyncio.Event()
    first_entered = asyncio.Event()
    release = asyncio.Event()
    capacity = StreamCapacity(limit=2)
    arrivals = 0

    async def blocked_ensure(*args):  # noqa: ARG001
        nonlocal arrivals
        arrivals += 1
        if arrivals == 1:
            first_entered.set()
        if arrivals == 2:
            entered.set()
        await release.wait()
        return "run-late"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", blocked_ensure)
    app, get_settings = _stream_app(
        monkeypatch, upstream=FakeUpstream([]), capacity=capacity, session_factory=maker,
    )
    tasks: list[asyncio.Task] = []

    def _send(name: str) -> asyncio.Task:
        return asyncio.create_task(
            _request(
                app,
                "POST",
                "/api/v1/conversations/luna/messages:stream",
                json={"message": name, "client_message_id": f"binding-{name}"},
            )
        )

    try:
        # 두 번째 요청을 곧바로 겹쳐 띄우면 단일 연결 SQLite 대역에서 admission
        # 트랜잭션이 중첩된다. 첫 요청이 run 바인딩 대기에 들어간 뒤에 띄운다.
        tasks.append(_send("one"))
        # This is a rendezvous deadline, not a latency assertion. Shared CI
        # runners may need more than one second for request admission.
        await asyncio.wait_for(first_entered.wait(), 5)
        tasks.append(_send("two"))
        await asyncio.wait_for(entered.wait(), 5)
        # 옛 상한(1)이라면 두 번째가 503 이었고 두 번째 요청 소유권은 남지 않았다.
        assert capacity.request_owners == 2
        assert capacity.binding_waiters == 2
        assert capacity.active_streams == 0
    finally:
        release.set()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        get_settings.cache_clear()
    assert capacity.request_owners == 0
    assert capacity.binding_waiters == 0
    assert capacity.active_streams == 0


@pytest.mark.asyncio
async def test_non_200_upstream_response_releases_capacity_after_body(monkeypatch, maker):
    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", _missing_generation)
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
    assert response.json()["detail"] == {"code": "GENERATION_IN_PROGRESS", "retryable": True}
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
async def test_disconnect_before_terminal_frame_closes_upstream(monkeypatch, maker):
    _, turn_id = await _seed_turn(maker)
    accepted = _accepted(mode="worker")
    upstream = FakeUpstream([accepted], stream_type=HangingAfterFirstStream)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="GET",
        path=f"/api/v1/conversations/luna/turns/{turn_id}/events",
    )
    response = await conversation_stream.stream_events(
        request,
        clients=request.app.state.clients,
        character_ref="luna",
        turn_id=turn_id,
        member_id=42,
        last_event_id=None,
    )
    try:
        await _invoke_with_downstream_disconnect(response)
    finally:
        get_settings.cache_clear()

    assert upstream.streams[0].closed is True


@pytest.mark.asyncio
async def test_disconnect_after_terminal_frame_does_not_schedule_recovery(monkeypatch, maker):
    _, turn_id = await _seed_turn(maker, generation_job_id="job-seeded")
    terminal = _output_ready("job-seeded", event_id=2)
    upstream = FakeUpstream([terminal], stream_type=HangingAfterFirstStream)

    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="GET",
        path=f"/api/v1/conversations/luna/turns/{turn_id}/events",
    )
    response = await conversation_stream.stream_events(
        request,
        clients=request.app.state.clients,
        character_ref="luna",
        turn_id=turn_id,
        member_id=42,
        last_event_id=None,
    )

    try:
        await _invoke_with_downstream_disconnect(response)
    finally:
        get_settings.cache_clear()
    assert upstream.streams[0].closed is True


@pytest.mark.asyncio
async def test_asgi_send_failure_after_downstream_disconnect_closes_upstream(
    monkeypatch, maker
):
    _, turn_id = await _seed_turn(maker)
    accepted = _accepted(mode="worker")
    upstream = FakeUpstream([accepted], stream_type=HangingAfterFirstStream)

    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="GET",
        path=f"/api/v1/conversations/luna/turns/{turn_id}/events",
    )
    response = await conversation_stream.stream_events(
        request,
        clients=request.app.state.clients,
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

    assert upstream.streams[0].closed is True






@pytest.mark.asyncio
async def test_relay_drops_validated_stale_attempt_frames_without_writing(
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
        session_factory=maker,
    )
    request = _asgi_request(
        app,
        method="GET",
        path=f"/api/v1/conversations/luna/turns/{turn_id}/events",
    )
    response = await conversation_stream.stream_events(
        request,
        clients=request.app.state.clients,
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
        # 중계는 커서조차 적지 않는다.
        assert turn.last_event_id == 4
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
    async def result(chat, member_id, run_id, client_message_id):
        return 200, _finite_generation(run_id=run_id, client_message_id=client_message_id,
                                      job_id="job-seeded", mode="worker", retryable=False,
                                      code="TEST_FAILURE")
    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", result)
    ensure_calls: list[tuple[object, ...]] = []

    async def unexpected_ensure_run(*args):
        ensure_calls.append(args)
        raise AssertionError("existing idempotent turn must not ensure a new run")

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", unexpected_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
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
        session_factory=maker,
    )
    payload = {"message": "hello", "client_message_id": "client-concurrent"}
    first = asyncio.create_task(
        _request(app, "POST", "/api/v1/conversations/luna/messages:stream", json=payload)
    )
    second = None
    try:
        await asyncio.wait_for(ensure_entered.wait(), timeout=5.0)
        second = asyncio.create_task(
            _request(
                app,
                "POST",
                "/api/v1/conversations/luna/messages:stream",
                json=payload,
            )
        )
        duplicate = await asyncio.wait_for(asyncio.shield(second), timeout=5.0)
        assert duplicate.status_code == 409
        assert duplicate.json()["detail"] == {"code": "CHAT_STREAM_ADMISSION_IN_PROGRESS"}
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
        session_factory=tracker,
    )
    request = _asgi_request(
        app,
        method="POST",
        path="/api/v1/conversations/luna/messages:stream",
    )

    response = await conversation_stream.stream_message(
        request,
        clients=request.app.state.clients,
        character_ref="luna",
        body=ChatStreamRequest(message="hello", client_message_id="client-1"),
        member_id=42,
    )
    # 컨텍스트·접수·run 바인딩·accepted 영수증은 모두 짧은 DB 작업이다.
    assert tracker.total_sessions >= 4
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
    _stub_ready_result(monkeypatch, job_id="job-seeded", mode="worker")
    _, turn_id = await _seed_turn(maker, generation_job_id="job-seeded")
    upstream = FakeUpstream([_output_ready("job-seeded", event_id=2)])
    tracker = TrackingFactory(maker)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=1),
        session_factory=tracker,
    )
    request = _asgi_request(
        app,
        method="GET",
        path=f"/api/v1/conversations/luna/turns/{turn_id}/events",
    )

    response = await conversation_stream.stream_events(
        request,
        clients=request.app.state.clients,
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
                clients=request.app.state.clients,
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
    assert response.json()["detail"] == {"code": "CLIENT_MESSAGE_ID_REUSED"}
    assert upstream.message_calls == []


@pytest.mark.asyncio
async def test_failed_upstream_open_releases_slot_for_idempotent_retry(monkeypatch, maker):
    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", _missing_generation)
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
    assert unavailable.json()["detail"] == {"code": "CHAT_STREAM_NOT_AVAILABLE"}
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


async def test_completed_stream_replay_is_available_after_exact_call_end(monkeypatch, maker):
    from app.models import ChatRunFinalization
    from app.services.conversation.finalization_types import RunIdentity
    from app.services.conversation import finalization as f
    from uuid import UUID
    character = await _seed_member_and_character(maker)
    async with maker() as db:
        from app.models import ChattingRoom
        room = await db.scalar(select(ChattingRoom).where(ChattingRoom.character_id == character.id))
        if room is None:
            from app.services.chat_stream.context import resolve_stream_context
            context = await resolve_stream_context(db, member_id=42, character_ref="luna")
            room_id = context.chatting_room_id
        else:
            room_id = room.id
        admitted = await ChatStreamLedger.admit(db, member_id=42, character_id=character.id,
            chatting_room_id=room_id, client_message_id="completed-closed", user_message="hello")
        identity = RunIdentity("run-closed", 42, character.id, UUID("11111111-1111-4111-8111-111111111111"))
        await f.bind_admitted_run(db, turn_id=admitted.turn.id, identity=identity)
        turn = admitted.turn
        turn.status, turn.generation_job_id, turn.generation_attempt, turn.terminal_event_id = "completed", "job-1", 1, 2
        row = await db.get(ChatRunFinalization, "run-closed")
        row.state, row.force_finalize, row.close_without_settlement = "succeeded", True, True
        await db.commit()
        binding = conversation_stream._turn_binding(turn, created=False)
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", maker)
    await conversation_stream._assert_generation_allowed(binding, run_id="run-closed")


@pytest.mark.parametrize('reconciliation', ['error', 'pending', 'wrong-terminal'])
async def test_terminal_is_withheld_without_exact_local_commit(monkeypatch, maker, reconciliation):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([_accepted(), _output_ready(event_id=2)])

    async def ensure_run(*args):
        return 'run-commit-gate'

    async def reconcile(*args, **kwargs):
        if reconciliation == 'error':
            raise RuntimeError('database apply failed')
        if reconciliation == 'pending':
            return False
        # A completed sweep alone is not proof that this exact frame committed.
        return True

    monkeypatch.setattr(conversation_stream.chat_svc, 'ensure_run_for_stream', ensure_run)
    monkeypatch.setattr(conversation_stream, 'reconcile_turns', reconcile)
    app, settings = _stream_app(monkeypatch, upstream=upstream,
        capacity=StreamCapacity(1), session_factory=maker)
    try:
        response = await _request(app, 'POST', '/api/v1/conversations/luna/messages:stream',
            json={'message': 'hello', 'client_message_id': 'commit-gate'})
        assert b'event: accepted' in response.content
        assert b'event: output_ready' not in response.content
        assert upstream.streams[0].closed
        async with maker() as db:
            turn = await db.scalar(select(ChatStreamTurn))
            assert turn.status == 'streaming'
            assert not list(await db.scalars(select(ChattingHistory)))
    finally:
        settings.cache_clear()


async def test_failed_local_apply_rolls_back_then_same_turn_replay_commits_once(monkeypatch, maker):
    from app.services.chat_stream import persistence

    await _seed_member_and_character(maker)
    _stub_ready_result(monkeypatch)
    upstream = FakeUpstream([_accepted(), _output_ready(event_id=2)])

    async def ensure_run(*args):
        return 'run-local-rollback'

    original = persistence._insert_output_ready_history

    async def fail_after_history_insert(*args, **kwargs):
        await original(*args, **kwargs)
        raise RuntimeError('apply transaction interrupted')

    monkeypatch.setattr(conversation_stream.chat_svc, 'ensure_run_for_stream', ensure_run)
    monkeypatch.setattr(persistence, '_insert_output_ready_history', fail_after_history_insert)
    app, settings = _stream_app(monkeypatch, upstream=upstream,
        capacity=StreamCapacity(1), session_factory=maker)
    try:
        first = await _request(app, 'POST', '/api/v1/conversations/luna/messages:stream',
            json={'message': 'hello', 'client_message_id': 'rollback-replay'})
        assert b'event: output_ready' not in first.content
        turn_id = first.headers['x-chat-turn-id']
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            assert turn.status == 'streaming'
            assert not list(await db.scalars(select(ChattingHistory)))
        monkeypatch.setattr(persistence, '_insert_output_ready_history', original)
        for _ in range(2):
            replay = await _request(app, 'GET',
                f'/api/v1/conversations/luna/turns/{turn_id}/events')
            assert b'event: output_ready' in replay.content
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            assert (turn.status, turn.generation_attempt, turn.terminal_event_id) == ('completed', 1, 2)
            assert len(list(await db.scalars(select(ChattingHistory)))) == 2
        assert len(upstream.message_calls) == 1
    finally:
        settings.cache_clear()


@pytest.mark.parametrize("segment_count", [1, 2])
async def test_receipt_terminal_applies_without_canonical_get_and_hides_metadata(monkeypatch, maker, segment_count):
    from tests.test_run_event_application import signed
    character = await _seed_member_and_character(maker)
    receipt = signed(dict(eventId='generation:2', eventKind='GENERATION_TERMINAL', schemaVersion=1,
        ownerId='42', runId='run-feed', characterUid=str(character.character_uid),
        chapterUid='11111111-1111-4111-8111-111111111111', stateVersion=1,
        committedAt='2026-09-09T00:00:00Z', jobId='job-1', attempt=1, turnNo=1,
        terminalEventId='2', outcome='READY', segmentCount=segment_count,
        canonicalResultRef=dict(ownerId='42',runId='run-feed',jobId='job-1',attempt=1,terminalEventId='2')))
    terminal = b'id: 2\nevent: output_ready\ndata: ' + json.dumps(dict(generationJobId='job-1',
        turnNo=1,attempt=1,segments=[{'segmentId':'segment-1','text':'hello'}],runEvent=receipt)).encode() + b'\n\n'
    upstream = FakeUpstream([_accepted(), terminal])
    async def ensure_run(*args):
        return 'run-feed'
    async def forbidden_get(*args):
        pytest.fail('receipt fast path fetched canonical body')
    monkeypatch.setenv('CHAT_RUN_EVENTS_ENABLED', 'true')
    monkeypatch.setattr(conversation_stream.chat_svc, 'ensure_run_for_stream', ensure_run)
    monkeypatch.setattr(conversation_stream.chat_svc, 'generation_result', forbidden_get)
    app, settings = _stream_app(monkeypatch, upstream=upstream, capacity=StreamCapacity(1), session_factory=maker)
    try:
        response = await _request(app,'POST','/api/v1/conversations/luna/messages:stream',
            json={'message':'hello','client_message_id':'feed-client'})
        assert (b'event: output_ready' in response.content) is (segment_count == 1)
        assert b'runEvent' not in response.content
        async with maker() as db:
            turn = await db.scalar(select(ChatStreamTurn))
            assert turn.status == ('completed' if segment_count == 1 else 'streaming')
            assert len(list(await db.scalars(select(ChattingHistory)))) == (2 if segment_count == 1 else 0)
    finally:
        settings.cache_clear()


@pytest.mark.parametrize("call_status", ["active", "ended"])
async def test_owned_turn_observation_ignores_end_admission_without_writes(monkeypatch, maker, call_status):
    from datetime import datetime, timezone
    from sqlalchemy import event
    from app.models import MemberCharacter, VideoChatting, CallFinalizationIntent

    character, turn_id = await _seed_turn(maker, generation_job_id="job-seeded")
    async with maker() as db:
        pair = await db.scalar(select(MemberCharacter).where(MemberCharacter.member_id == 42))
        call = VideoChatting(id=901, member_id=42, character_id=character.id,
            member_character_id=pair.id, status=call_status)
        db.add(call)
        await db.flush()
        db.add(CallFinalizationIntent(call_id=901,
            end_requested_at=datetime.now(timezone.utc)))
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.video_chatting_id = 901
        await db.commit()
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", maker)
    statements = []
    engine = maker.kw["bind"].sync_engine
    def capture(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)
    event.listen(engine, "before_cursor_execute", capture)
    try:
        context, binding = await conversation_stream._owned_turn(
            member_id=42, character_ref="luna", turn_id=turn_id)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert context.video_chatting_id == 901
    assert binding.run_id == "run-seeded"
    assert not any(s.lstrip().split()[0].upper() in {"INSERT", "UPDATE", "DELETE"} for s in statements)
    upstream = FakeUpstream([])
    app, settings = _stream_app(monkeypatch, upstream=upstream,
        capacity=StreamCapacity(1), session_factory=maker)
    try:
        response = await _request(app, "GET",
            f"/api/v1/conversations/luna/turns/{turn_id}/events",
            headers={"Last-Event-ID": "1"})
        assert response.status_code == 200
        assert upstream.events_calls == [{"member_id": 42, "run_id": "run-seeded", "last_event_id": 1}]
        assert upstream.message_calls == []
    finally:
        settings.cache_clear()


@pytest.mark.parametrize("case, expected", [
    ("foreign_owner", 404), ("missing_turn", 404), ("wrong_character", 404),
    ("missing_character", 404), ("disabled_character", 409),
])
async def test_owned_turn_observation_retains_identity_and_eligibility(monkeypatch, maker, case, expected):
    character, turn_id = await _seed_turn(maker, generation_job_id="job-seeded")
    member_id, character_ref = 42, "luna"
    async with maker() as db:
        if case == "wrong_character":
            other = await _seed_character(db, handle="other", chat_ready=True)
            character_ref = str(other.id)
        if case == "disabled_character":
            stored = await db.get(Character, character.id)
            stored.chat_enabled = False
        await db.commit()
    if case == "foreign_owner":
        member_id = 43
    elif case == "missing_turn":
        turn_id = "missing"
    elif case == "missing_character":
        character_ref = "missing"
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", maker)
    with pytest.raises(DomainError) as exc:
        await conversation_stream._owned_turn(member_id=member_id, character_ref=character_ref, turn_id=turn_id)
    assert exc.value.status_code == expected


@pytest.mark.parametrize(
    ('action', 'ensure_method', 'body'),
    [
        ('messages:stream', 'ensure_run_for_stream', {'message': 'hello', 'client_message_id': 'locale-rejected'}),
        ('opening:stream', 'ensure_run', {}),
    ],
)
async def test_locale_unavailable_is_409_and_releases_admission(
    monkeypatch, maker, action, ensure_method, body,
):
    await _seed_member_and_character(maker)
    upstream = FakeUpstream([])
    capacity = StreamCapacity(limit=1)

    async def reject_locale(*args):
        raise HTTPException(409, detail={'code': 'LOCALE_NOT_AVAILABLE', 'locale': 'ja'})

    monkeypatch.setattr(conversation_stream.chat_svc, ensure_method, reject_locale)
    app, settings_getter = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker,
    )
    try:
        response = await _request(
            app, 'POST', f'/api/v1/conversations/luna/{action}', json=body,
        )
    finally:
        settings_getter.cache_clear()
    assert response.status_code == 409
    assert response.json()["detail"] == {'code': 'LOCALE_NOT_AVAILABLE', 'locale': 'ja'}
    assert capacity.active == 0
    assert upstream.message_calls == []
    async with maker() as session:
        assert await session.scalar(select(ChatStreamTurn.id)) is None


_OBSERVATION = {
    "v": 1,
    "camera": "on",
    "items": [
        {"key": "face.mouth_open", "for_s": 2.4, "ago_s": 0.0, "count_5m": 2},
        {"key": "hand.open_palm", "for_s": 1.1, "ago_s": 0.0, "side": "right",
         "where": "on_mouth"},
    ],
}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "sent, forwarded",
    [
        (_OBSERVATION, _OBSERVATION),
        # 모르는 키 항목은 그 항목만 빠진다.
        ({**_OBSERVATION, "items": [*_OBSERVATION["items"], {"key": "face.age", "ago_s": 0}]},
         _OBSERVATION),
        # 틀린 버전은 관찰만 버리고 턴은 그대로 간다(422 아님).
        ({**_OBSERVATION, "v": 2}, None),
        ({**_OBSERVATION, "camera": "off"}, None),
        (None, None),
    ],
    ids=["valid", "unknown-key", "bad-version", "camera-off", "absent"],
)
async def test_stream_forwards_observation_without_touching_turn_ledger(
    monkeypatch, maker, sent, forwarded
):
    """관찰은 chat-svc 로만 간다. 원장의 user_message·fingerprint 는 메시지만으로 정해진다.

    같은 client_message_id 의 재시도가 다른 관찰을 실어도 같은 턴이어야 하므로, 관찰이 원장
    어디에든 들어가면 재시도가 충돌로 읽힌다.
    """
    from app.services.chat_stream.ledger import user_message_fingerprint

    await _seed_member_and_character(maker)
    _stub_ready_result(monkeypatch)
    upstream = FakeUpstream([_accepted(), _output_ready(event_id=2)])

    async def fake_ensure_run(*args):  # noqa: ARG001
        return "run-1"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch,
        upstream=upstream,
        capacity=StreamCapacity(limit=2),
        session_factory=maker,
    )
    payload: dict[str, object] = {"message": "hello", "client_message_id": "client-obs"}
    if sent is not None:
        payload["observation"] = sent
    retry = {
        **payload,
        "observation": {"v": 1, "camera": "on", "items": [{"key": "head.nod", "ago_s": 1}]},
    }
    try:
        response = await _request(
            app, "POST", "/api/v1/conversations/luna/messages:stream", json=payload
        )
        # 같은 id 의 재시도가 다른 관찰을 실어도 같은 턴이다 — 409 로 읽히면 안 된다.
        retried = await _request(
            app, "POST", "/api/v1/conversations/luna/messages:stream", json=retry
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert retried.status_code == 200, retried.text
    assert retried.headers["x-chat-turn-id"] == response.headers["x-chat-turn-id"]
    assert upstream.message_calls[0]["observation"] == forwarded
    assert upstream.message_calls[0]["user_message"] == "hello"
    async with maker() as session:
        turn = await session.scalar(
            select(ChatStreamTurn).where(ChatStreamTurn.client_message_id == "client-obs")
        )
        rows = list(await session.scalars(select(ChattingHistory)))
    assert turn is not None
    assert turn.user_message in ("hello", "")
    assert turn.user_message_fingerprint == user_message_fingerprint("hello")
    stored = repr({c.name: getattr(turn, c.name) for c in ChatStreamTurn.__table__.columns})
    stored += repr([row.content for row in rows])
    assert "face." not in stored and "hand." not in stored


@pytest.mark.asyncio
async def test_stream_turn_carries_verified_asides_for_its_call(monkeypatch, maker):
    """먼저 건넨 한마디의 서명 토큰은 같은 통화의 다음 발화에서만 관찰 asides 로 넘어간다."""
    from app.services.conversation.call_aside import sign_aside

    from app.models import MemberCharacter, VideoChatting

    character = await _seed_member_and_character(maker)
    async with maker() as session:
        pair = MemberCharacter(member_id=42, character_id=character.id)
        session.add(pair)
        await session.flush()
        session.add(VideoChatting(id=77, member_id=42, character_id=character.id,
                                  member_character_id=pair.id, status="active"))
        await session.commit()
    _stub_ready_result(monkeypatch)
    upstream = FakeUpstream([_accepted(), _output_ready(event_id=2)])

    async def fake_ensure_run(*args):  # noqa: ARG001
        return "run-1"

    async def no_binding_wait(*args, **kwargs):  # noqa: ARG001
        return False

    monkeypatch.setattr(conversation_stream, "_needs_binding_wait", no_binding_wait)
    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_call", fake_ensure_run)
    app, get_settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=StreamCapacity(limit=2), session_factory=maker
    )
    payload = {
        "message": "응 하트야",
        "client_message_id": "client-aside",
        "asides": [
            sign_aside(call_id=77, key="hand.finger_heart", text="어? 하트?"),
            sign_aside(call_id=78, key="hand.wave", text="다른 통화"),
            "forged.token",
        ],
    }
    try:
        response = await _request(
            app, "POST", "/api/v1/conversations/luna/messages:stream", json=payload
        )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200, response.text
    forwarded = upstream.message_calls[0]["observation"]
    assert forwarded["camera"] == "off" and forwarded["items"] == []
    assert [(a["key"], a["text"]) for a in forwarded["asides"]] == [("hand.finger_heart", "어? 하트?")]
    async with maker() as session:
        turn = await session.scalar(
            select(ChatStreamTurn).where(ChatStreamTurn.client_message_id == "client-aside")
        )
    stored = repr({c.name: getattr(turn, c.name) for c in ChatStreamTurn.__table__.columns})
    assert "하트" not in stored.replace("응 하트야", "")
