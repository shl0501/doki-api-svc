from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import BigInteger, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401 — register every model before creating the test schema.
from app.api.deps import get_member_id_allow_dev
from app.api.routes import conversation_stream
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app
from app.models.character.character import Character
from app.models.character.character_stage import CharacterStage
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member import Member
from app.services.auth.jwt_tokens import create_access_token
from app.services.character.chat_svc_http import ChatSvcRest
from app.services.character_chat.service import get_chat_llm_client, get_turn_planner
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.context import resolve_stream_context
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.upstream import ChatSvcUpstream
from app.services.chat_stream.types import GenerationExecutionMode, StreamTurnStatus
from app.config import get_settings


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(type_, compiler, **kw):  # noqa: ARG001
    return "INTEGER"


class _Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]):
        self._chunks = chunks
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


class _DisconnectingStream(httpx.AsyncByteStream):
    def __init__(self, first_chunk: bytes, upstream_release: asyncio.Event):
        self._first_chunk = first_chunk
        self._upstream_release = upstream_release
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield self._first_chunk
        await self._upstream_release.wait()

    async def aclose(self) -> None:
        self.closed = True


def _accepted(job_id: str, *, mode: str = "inline", event_id: int = 1) -> bytes:
    return (
        f'id: {event_id}\nevent: accepted\ndata: {{"generationJobId":"{job_id}",'
        f'"turnNo":1,"attempt":1,"status":"accepted",'
        f'"executionMode":"{mode}"}}\n\n'
    ).encode()


def _output_ready(job_id: str, texts: list[str], *, event_id: int) -> bytes:
    segments = ",".join(
        json.dumps(
            {"segmentId": f"segment-{index}", "text": text},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        for index, text in enumerate(texts, start=1)
    )
    return (
        f'id: {event_id}\nevent: output_ready\ndata: '
        f'{{"generationJobId":"{job_id}","turnNo":1,"attempt":1,'
        f'"segments":[{segments}]}}\n\n'
    ).encode()


class _ASGIExchange:
    def __init__(
        self,
        app,
        *,
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
        body: bytes = b"",
        downstream_disconnect: asyncio.Event | None = None,
    ):
        self.app = app
        self.method = method
        self.path = path
        self.headers = headers or {}
        self.body = body
        self.downstream_disconnect = downstream_disconnect or asyncio.Event()
        self.status: int | None = None
        self.response_headers: dict[str, str] = {}
        self.response_body = bytearray()
        self.started = asyncio.Event()
        self.body_sent = asyncio.Event()

    async def run(self) -> None:
        received_request = False

        async def receive() -> dict:
            nonlocal received_request
            if not received_request:
                received_request = True
                return {
                    "type": "http.request",
                    "body": self.body,
                    "more_body": False,
                }
            await self.downstream_disconnect.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            if message["type"] == "http.response.start":
                self.status = message["status"]
                self.response_headers = {
                    key.decode().lower(): value.decode()
                    for key, value in message["headers"]
                }
                self.started.set()
            elif message["type"] == "http.response.body":
                self.response_body.extend(message.get("body", b""))
                if message.get("body"):
                    self.body_sent.set()

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": self.method,
            "scheme": "http",
            "path": self.path,
            "raw_path": self.path.encode(),
            "query_string": b"",
            # Host 를 빼면 TrustedHostMiddleware 가 라우트에 닿기 전에 400 을 낸다.
            "headers": [
                (name.lower().encode(), value.encode())
                for name, value in {"host": "localhost", **self.headers}.items()
            ],
            "client": ("testclient", 50000),
            "server": ("testserver", 80),
            "app": self.app,
        }
        await self.app(scope, receive, send)


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
async def maker(tmp_path, monkeypatch):
    from tests.finalization_helpers import stub_run_identity
    stub_run_identity(monkeypatch)
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'integration.db'}",
        connect_args={"timeout": 10.0},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    yield session_maker
    await engine.dispose()


async def _seed_character(
    maker: async_sessionmaker[AsyncSession],
    *,
    member_id: int,
    handle: str,
    delegated: bool = True,
) -> tuple[int, int]:
    async with maker() as db:
        db.add(Member(id=member_id, nickname=f"member-{member_id}"))
        character = Character(
            name=f"Character {handle}",
            handle=handle,
            chat_enabled=delegated,
        )
        if delegated:
            character.stages.extend(
                CharacterStage(mode="MISSION" if number <= 3 else "FREE_CHAT", entry_relationship_stage={1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}.get(number, "DATING"), title=f"{number}장", goal=f"{number}장 목표", turn_limit=15 if number <= 3 else None, chat_content_revision=f"chapter-{number}-v1", synced_at=datetime.now(timezone.utc), stage_no=number)
                for number in (1, 2, 3, 4)
            )
        db.add(character)
        await db.flush()
        context = await resolve_stream_context(
            db, member_id=member_id, character_ref=handle
        )
        await db.commit()
        return character.id, context.chatting_room_id


async def _seed_turn(
    maker: async_sessionmaker[AsyncSession],
    *,
    member_id: int,
    handle: str,
    client_message_id: str,
    run_id: str,
    user_message: str = "hello",
    generation_job_id: str | None = None,
) -> tuple[int, str]:
    character_id, room_id = await _seed_character(
        maker, member_id=member_id, handle=handle
    )
    async with maker() as db:
        admitted = await ChatStreamLedger.admit(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=room_id,
            client_message_id=client_message_id,
            user_message=user_message,
        )
        await ChatStreamLedger.bind_run(
            db, turn_id=admitted.turn.id, run_id=run_id
        )
        if generation_job_id is not None:
            admitted.turn.generation_job_id = generation_job_id
            admitted.turn.generation_attempt = 1
            admitted.turn.execution_mode = GenerationExecutionMode.WORKER.value
            admitted.turn.status = StreamTurnStatus.STREAMING
        await db.commit()
        return room_id, admitted.turn.id


def _configure(monkeypatch, *, enabled: bool, debug: bool = True) -> None:
    monkeypatch.setenv("CHAT_STREAM_ENABLED", str(enabled).lower())
    monkeypatch.setenv("DEBUG", str(debug).lower())
    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    monkeypatch.setenv("CHAT_SVC_INTERNAL_TOKEN", "integration-internal-token")
    monkeypatch.setenv("TTS_ENABLED", "false")
    monkeypatch.setenv("JWT_SECRET", "task7-integration-secret-0123456789")
    if not debug:
        monkeypatch.setenv("ALLOWED_HOSTS", "localhost")
    get_settings.cache_clear()


def _app_with_stream_resources(
    monkeypatch,
    *,
    maker,
    upstream: ChatSvcUpstream,
    capacity: StreamCapacity | None = None,
):
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", maker)
    app = create_app()
    app.state.chat_stream_upstream = upstream
    app.state.chat_stream_capacity = capacity or StreamCapacity(limit=100)
    return app


async def _http_request(app, method: str, path: str, **kwargs) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://localhost"
    ) as client:
        return await client.request(method, path, **kwargs)


async def _wait_until(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError("condition was not reached before timeout")
        await asyncio.sleep(0)


async def _wait_for_turn_status(
    maker: async_sessionmaker[AsyncSession],
    turn_id: str,
    expected: StreamTurnStatus,
    timeout: float = 5.0,
) -> None:
    async def completed() -> bool:
        async with maker() as db:
            turn = await db.get(ChatStreamTurn, turn_id)
            return turn is not None and turn.status == expected

    deadline = asyncio.get_running_loop().time() + timeout
    while not await completed():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError(f"turn {turn_id} did not reach {expected}")
        await asyncio.sleep(0)


@pytest.mark.asyncio
@pytest.mark.parametrize("finite_ready", [False, True])
async def test_production_stream_relays_fragmented_success_end_to_end(
    monkeypatch, maker, finite_ready
):
    _configure(monkeypatch, enabled=True)
    character_id, room_id = await _seed_character(maker, member_id=42, handle="luna")
    async with maker() as db:
        character_uid = (await db.get(Character, character_id)).character_uid
    frames = [
        _accepted("job-7"),
        b'event: draft_delta\ndata: {"generationJobId":"job-7",'
        b'"turnNo":1,"attempt":1,"draftId":"draft-1","seq":0,'
        b'"text":"Hel"}\n\n',
        b'id: 2\nevent: sentence\ndata: {"generationJobId":"job-7",'
        b'"turnNo":1,"attempt":1,"seq":0,"segmentId":"segment-1",'
        b'"text":"Hello"}\n\n',
        _output_ready("job-7", ["Hello.", "How are you?"], event_id=3),
    ]
    raw = b"".join(frames)
    stream = _Chunks([raw[:5], raw[5:17], raw[17:46], raw[46:91], raw[91:]])
    captured: dict[str, object] = {}
    finite_requests = []
    source_time = datetime(2026, 9, 4, 9, 30, tzinfo=timezone.utc)

    async def chat_svc(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            finite_requests.append(request)
            assert request.url.path == "/v1/runs/run-7/generation"
            assert request.url.params["clientMessageId"] == "client-7"
            if not finite_ready:
                return httpx.Response(503)
            return httpx.Response(200, json={
                "runId": "run-7", "clientMessageId": "client-7",
                "generationJobId": "job-7", "turnNo": 1, "attempt": 1,
                "executionMode": "inline", "status": "ready", "userMessage": "hello",
                "terminal": {
                    "eventId": 3, "eventType": "output_ready",
                    "occurredAt": source_time.isoformat(),
                    "data": {"turnNo": 1, "segments": [
                        {"segmentId": "segment-1", "text": "Hello."},
                        {"segmentId": "segment-2", "text": "How are you?"},
                    ]},
                },
            })
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["json"] = json.loads(request.content)
        return httpx.Response(
            200,
            headers={
                "Content-Type": "text/event-stream; charset=utf-8",
                "X-Request-Id": "request-7",
            },
            stream=stream,
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(chat_svc))
    monkeypatch.setattr(conversation_stream.chat_svc, "_transport", ChatSvcRest(client, get_settings()))
    upstream = ChatSvcUpstream(client, get_settings())
    app = _app_with_stream_resources(
        monkeypatch,
        maker=maker,
        upstream=upstream,
    )
    ensure_run_calls = []

    async def ensure_run(member_id: int, character_id: int, character_uid) -> str:
        ensure_run_calls.append((member_id, character_id, character_uid))
        return "run-7"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run)

    try:
        response = await _http_request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            headers={"Authorization": f"Bearer {create_access_token(42)}"},
            json={
                "message": "  hello  ",
                "client_message_id": "  client-7  ",
                "tts_client_id": "tts-7",
            },
        )
    finally:
        await client.aclose()

    assert response.status_code == 200
    assert response.content == (raw if finite_ready else b"".join(frames[:-1]))
    assert response.headers["x-chat-turn-id"]
    assert response.headers["x-request-id"] == "request-7"
    assert ensure_run_calls == [(42, character_id, character_uid)]
    assert captured["method"] == "POST"
    assert captured["url"] == (
        "http://chat-svc.test/v1/runs/run-7/messages:stream"
    )
    assert captured["json"] == {
        "userMessage": "hello",
        "clientMessageId": "client-7",
        "ttsClientId": "tts-7",
        "targetAttempt": 1,
    }
    headers = captured["headers"]
    assert isinstance(headers, dict)
    assert headers["x-user-id"] == "42"
    assert headers["x-rqc-internal-token"] == "integration-internal-token"
    assert len(finite_requests) == 1
    assert finite_requests[0].headers["x-user-id"] == "42"
    assert finite_requests[0].headers["x-rqc-internal-token"] == "integration-internal-token"

    # Accepted identity is durable before relay. Only the finite canonical result
    # authorizes terminal/history writes; an SSE terminal alone cannot do so.
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, response.headers["x-chat-turn-id"])
        rows = list(
            await db.scalars(
                select(ChattingHistory)
                .where(ChattingHistory.chatting_room_id == room_id)
                .order_by(ChattingHistory.id)
            )
        )
        room = await db.get(ChattingRoom, room_id)

    assert turn is not None
    assert turn.status == (StreamTurnStatus.COMPLETED if finite_ready else StreamTurnStatus.STREAMING)
    assert turn.generation_job_id == "job-7"
    assert turn.generation_attempt == 1
    assert turn.execution_mode == GenerationExecutionMode.INLINE
    assert room is not None
    if finite_ready:
        assert turn.terminal_event_id == 3
        assert [(row.chat_segment_index, row.sender_type, row.content) for row in rows] == [
            (-1, "user", None), (0, "character", None), (1, "character", None),
        ]
        assert all(row.chat_stream_turn_id == turn.id for row in rows)
        assert rows[0].occurred_at == turn.created_at
        assert all(row.occurred_at.replace(tzinfo=timezone.utc) == source_time for row in rows[1:])
        assert room.last_chatting_id == rows[-1].id
    else:
        assert turn.last_event_id == 1
        assert turn.terminal_event_id is None
        assert rows == []
        assert room.last_chatting_id is None
    assert stream.closed is True


@pytest.mark.asyncio
async def test_flag_rollback_preserves_reconnect_and_legacy_json_contract(
    monkeypatch, maker
):
    room_id, turn_id = await _seed_turn(
        maker,
        member_id=42,
        handle="luna",
        client_message_id="client-existing",
        run_id="run-existing",
        generation_job_id="job-existing",
    )
    output_ready = _output_ready(
        "job-existing", ["Existing reply."], event_id=4
    )
    streams: list[_Chunks] = []
    requests: list[httpx.Request] = []
    finite_requests: list[httpx.Request] = []

    async def chat_svc(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/runs/run-existing/generation":
            finite_requests.append(request)
            assert request.method == "GET"
            assert request.url.params["clientMessageId"] == "client-existing"
            return httpx.Response(503)
        requests.append(request)
        stream = _Chunks([output_ready])
        streams.append(stream)
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, stream=stream
        )

    _configure(monkeypatch, enabled=False)
    client = httpx.AsyncClient(transport=httpx.MockTransport(chat_svc))
    monkeypatch.setattr(conversation_stream.chat_svc, "_transport", ChatSvcRest(client, get_settings()))
    upstream = ChatSvcUpstream(client, get_settings())
    app = _app_with_stream_resources(
        monkeypatch,
        maker=maker,
        upstream=upstream,
        capacity=StreamCapacity(limit=2),
    )
    token = create_access_token(42)

    try:
        hidden = await _http_request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            headers={"Authorization": f"Bearer {token}"},
            json={"message": "new", "client_message_id": "client-new"},
        )
        reconnect = await _http_request(
            app,
            "GET",
            f"/api/v1/conversations/luna/turns/{turn_id}/events",
            headers={
                "Authorization": f"Bearer {token}",
                "Last-Event-ID": "3",
            },
        )
        assert hidden.status_code == 404
        assert reconnect.status_code == 200
        # Rollback keeps the observer route available, but an unavailable
        # canonical apply cannot authorize terminal delivery.
        assert reconnect.content == b""
        assert reconnect.headers["x-chat-turn-id"] == turn_id
        assert len(requests) == 1
        assert requests[0].method == "GET"
        assert requests[0].headers["last-event-id"] == "3"
        assert len(finite_requests) == 1

        _configure(monkeypatch, enabled=False, debug=False)
        production_app = create_app()
        dev_hidden = await _http_request(
            production_app,
            "GET",
            "/api/v1/dev/chat/runs/run-existing/events",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert dev_hidden.status_code == 404

        _configure(monkeypatch, enabled=False, debug=True)
        legacy_app = _app_with_stream_resources(
            monkeypatch,
            maker=maker,
            upstream=upstream,
            capacity=StreamCapacity(limit=2),
        )

        async def legacy_ensure_run(*args, **kwargs):  # noqa: ARG001
            return "legacy-run"

        async def legacy_send_turn(
            member_id: int, run_id: str, text: str, *, character_id=None, tts_client_id=None
        ):
            return ["Legacy reply."]

        monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", legacy_ensure_run)
        # 기존 JSON 엔드포인트는 stage 기반 ensure_run 을 그대로 쓴다. 스트림용과 갈라져
        # 있으므로 둘 다 세워야 legacy 경로가 로컬 LLM 으로 떨어지지 않는다.
        monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run", legacy_ensure_run)
        monkeypatch.setattr(conversation_stream.chat_svc, "send_turn", legacy_send_turn)

        async def override_db():
            async with maker() as db:
                yield db

        legacy_app.dependency_overrides[get_db] = override_db
        legacy_app.dependency_overrides[get_member_id_allow_dev] = lambda: 42
        legacy_app.dependency_overrides[get_chat_llm_client] = lambda: object()
        legacy_app.dependency_overrides[get_turn_planner] = lambda: object()
        legacy = await _http_request(
            legacy_app,
            "POST",
            "/api/v1/conversations/luna/messages",
            headers={"Authorization": f"Bearer {token}"},
            json={"message": "legacy"},
        )
    finally:
        await client.aclose()

    assert legacy.status_code == 201
    payload = legacy.json()
    assert len(payload["replies"]) == 1
    assert payload["replies"][0]["message_id"] > 0
    assert payload["replies"][0]["reply"] == "Legacy reply."
    assert payload["room_id"] == room_id
    assert payload["model"] == "chat-svc"
    assert payload["audio_media_key"] == ""
    assert payload["video_media_key"] == ""
    assert payload["audio_url"] is None
    assert payload["playback"] is None
    assert payload["photo"] is None
