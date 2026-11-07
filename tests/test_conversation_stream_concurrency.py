from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timezone
from urllib.parse import unquote

import httpx
import pytest
from fastapi import Request
from sqlalchemy import BigInteger
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401
from app.api.routes.conversation_stream import get_stream_member_id
from app.api.routes import conversation_stream
from app.db.base import Base
from app.main import create_app
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.context import resolve_stream_context
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.upstream import ChatSvcUpstream
from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_stage import CharacterStage
from app.models.member.member import Member
from tests.chat_clients import stub_clients


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(type_, compiler, **kw):  # noqa: ARG001
    return "INTEGER"


class _CapacityStream(httpx.AsyncByteStream):
    def __init__(self, owner, run_id: str, release: asyncio.Event):
        self.owner = owner
        self.run_id = run_id
        self.release = release
        self.closed = False
        self._iterator = None

    def __aiter__(self) -> AsyncIterator[bytes]:
        self._iterator = self._iterate()
        return self._iterator

    async def _iterate(self) -> AsyncIterator[bytes]:
        self.owner.active += 1
        self.owner.peak_active = max(self.owner.peak_active, self.owner.active)
        try:
            yield (
                f'id: 1\nevent: accepted\ndata: '
                f'{{"generationJobId":"job-{self.run_id}","turnNo":1,'
                f'"status":"accepted","attempt":1,"executionMode":"worker"}}\n\n'
            ).encode()
            await self.release.wait()
            yield (
                f'id: 2\nevent: output_ready\ndata: '
                f'{{"generationJobId":"job-{self.run_id}","turnNo":1,'
                f'"attempt":1,"segments":[{{"segmentId":"segment-1",'
                f'"text":"ok"}}]}}\n\n'
            ).encode()
        finally:
            self.owner.active -= 1

    async def aclose(self) -> None:
        # Model HTTPX transport closure, not eventual async-generator GC.
        if self._iterator is not None:
            await self._iterator.aclose()
            self._iterator = None
        self.closed = True


class _SharedFakeUpstream:
    def __init__(self, expected_members: dict[str, int]):
        self.active = 0
        self.peak_active = 0
        self.calls: list[dict[str, object]] = []
        self.releases: dict[str, asyncio.Event] = {}
        self.expected_members = expected_members

    async def handler(self, request: httpx.Request) -> httpx.Response:
        run_id = unquote(request.url.path.split("/runs/", 1)[1].split("/", 1)[0])
        assert request.method == "GET"
        assert request.url.path == f"/v1/runs/{run_id}/events"
        assert run_id in self.expected_members
        assert request.headers["accept"] == "text/event-stream"
        assert request.headers["x-user-id"] == str(self.expected_members[run_id])
        assert request.headers["x-rqc-internal-token"] == "capacity-internal-token"
        self.calls.append(
            {
                "method": request.method,
                "run_id": run_id,
                "path": request.url.path,
                "user_id": request.headers["x-user-id"],
            }
        )
        release = self.releases.setdefault(run_id, asyncio.Event())
        stream = _CapacityStream(self, run_id, release)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=stream,
        )


class _SessionProbe:
    def __init__(self, maker):
        self.maker = maker
        self.open_sessions = 0

    def __call__(self):
        return _TrackedSession(self, self.maker())


class _TrackedSession:
    def __init__(self, owner: _SessionProbe, context):
        self.owner = owner
        self.context = context
        self.closed = False
        # Count every constructed, unclosed session, including the explicit
        # close/invalidate API used by the cancellation-draining DB wrapper.
        self.owner.open_sessions += 1

    def __getattr__(self, name):
        return getattr(self.context, name)

    async def __aenter__(self):
        await self.context.__aenter__()
        return self

    async def __aexit__(self, *args):
        try:
            return await self.context.__aexit__(*args)
        finally:
            self._released()

    def _released(self):
        if not self.closed:
            self.closed = True
            self.owner.open_sessions -= 1

    async def close(self):
        await self.context.close()
        self._released()

    async def invalidate(self):
        await self.context.invalidate()
        self._released()


class _Exchange:
    def __init__(
        self,
        app,
        *,
        path: str,
        headers: dict[str, str],
        capture_body: bool = False,
    ):
        self.app = app
        self.path = path
        self.headers = headers
        self.capture_body = capture_body
        self.status: int | None = None
        self.response_headers: dict[str, str] = {}
        self.response_body = bytearray()

    async def run(self) -> None:
        received = False

        async def receive() -> dict:
            nonlocal received
            if not received:
                received = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await asyncio.Event().wait()
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            if message["type"] == "http.response.start":
                self.status = message["status"]
                self.response_headers = {
                    key.decode().lower(): value.decode()
                    for key, value in message["headers"]
                }
            elif (
                self.capture_body
                and message["type"] == "http.response.body"
            ):
                self.response_body.extend(message.get("body", b""))

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "method": "GET",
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
    async def missing_generation(*args, **kwargs):
        return 404, None

    monkeypatch.setattr(
        "app.services.character.chat_svc.generation_result", missing_generation
    )
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'capacity.db'}",
        connect_args={"timeout": 10.0},
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    session_maker = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    yield session_maker
    await engine.dispose()


async def _seed_stream_turns(maker, count: int) -> list[tuple[int, str, str]]:
    turns: list[tuple[int, str, str]] = []
    async with maker() as db:
        for index in range(count):
            member_id = index + 1
            handle = f"character-{index}"
            run_id = f"run-{index}"
            member = Member(id=member_id, nickname=f"member-{index}")
            character = Character(
                name=f"Character {index}",
                handle=handle,
                chat_enabled=True,
            )
            character.stages.extend(
                CharacterStage(mode="MISSION" if number <= 3 else "FREE_CHAT", entry_relationship_stage={1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}.get(number, "DATING"), title=f"{number}장", goal=f"{number}장 목표", turn_limit=15 if number <= 3 else None, chat_content_revision=f"chapter-{number}-v1", synced_at=datetime.now(timezone.utc), stage_no=number)
                for number in (1, 2, 3, 4)
            )
            db.add_all([member, character])
            await db.flush()
            context = await resolve_stream_context(
                db, member_id=member_id, character_ref=handle
            )
            admitted = await ChatStreamLedger.admit(
                db,
                member_id=member_id,
                character_id=context.character_id,
                chatting_room_id=context.chatting_room_id,
                client_message_id=f"client-{index}",
                user_message="hello",
            )
            await ChatStreamLedger.bind_run(
                db, turn_id=admitted.turn.id, run_id=run_id
            )
            turns.append((member_id, handle, admitted.turn.id))
        await db.commit()
    return turns


async def _wait_until(predicate: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not predicate():
        if asyncio.get_running_loop().time() >= deadline:
            raise AssertionError("condition was not reached before timeout")
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_process_capacity_allows_100_rejects_101_reuses_slot_and_returns_to_zero(
    monkeypatch, maker
):
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    monkeypatch.setenv("CHAT_SVC_INTERNAL_TOKEN", "capacity-internal-token")
    monkeypatch.setenv("DEBUG", "true")
    get_settings.cache_clear()
    turns = await _seed_stream_turns(maker, 101)
    expected_members = {f"run-{index}": index + 1 for index in range(101)}
    fake_upstream = _SharedFakeUpstream(expected_members)
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(fake_upstream.handler),
        limits=httpx.Limits(max_connections=120, max_keepalive_connections=20),
    )
    upstream = ChatSvcUpstream(client, get_settings())
    session_probe = _SessionProbe(maker)
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", session_probe)
    app = create_app()
    app.state.clients = stub_clients(chat_stream=upstream)
    app.state.chat_stream_capacity = StreamCapacity(limit=100)

    def member_from_test_header(request: Request):
        return int(request.headers["x-test-member"])

    app.dependency_overrides[get_stream_member_id] = member_from_test_header
    exchanges = [
        _Exchange(
            app,
            path=(
                f"/api/v1/conversations/{handle}/turns/{turn_id}/events"
            ),
            headers={"X-Test-Member": str(member_id)},
        )
        for member_id, handle, turn_id in turns[:100]
    ]
    tasks = [asyncio.create_task(exchange.run()) for exchange in exchanges]

    try:
        await _wait_until(
            lambda: len(fake_upstream.calls) == 100
            and fake_upstream.active == 100
            and all(exchange.status == 200 for exchange in exchanges)
        )
        assert app.state.chat_stream_capacity.active == 100
        assert fake_upstream.peak_active == 100
        assert session_probe.open_sessions == 0
        assert len({call["run_id"] for call in fake_upstream.calls}) == 100

        rejected = _Exchange(
            app,
            path=(
                f"/api/v1/conversations/{turns[100][1]}"
                f"/turns/{turns[100][2]}/events"
            ),
            headers={"X-Test-Member": str(turns[100][0])},
            capture_body=True,
        )
        # 상한은 "언젠가는 온다"의 liveness 경계다 — 속도 단언이 아니다. 거절은 즉시 나오지만,
        # 공용 CI 러너가 느린 순간에 0.5초는 코드가 멀쩡해도 넘긴다(2026-09-04 ci run #38).
        await asyncio.wait_for(rejected.run(), timeout=5.0)
        assert rejected.status == 503
        assert json.loads(rejected.response_body)["detail"] == {"code": "CHAT_STREAM_CAPACITY_EXCEEDED", "retryable": True}
        assert rejected.response_headers["retry-after"] == "1"
        assert len(fake_upstream.calls) == 100
        assert len({call["run_id"] for call in fake_upstream.calls}) == 100

        fake_upstream.releases["run-0"].set()
        await tasks[0]
        replacement = _Exchange(
            app,
            path=(
                f"/api/v1/conversations/{turns[100][1]}"
                f"/turns/{turns[100][2]}/events"
            ),
            headers={"X-Test-Member": str(turns[100][0])},
        )
        replacement_task = asyncio.create_task(replacement.run())
        await _wait_until(
            lambda: replacement.status == 200
            and fake_upstream.active == 100
            and len(fake_upstream.calls) == 101
        )
        assert session_probe.open_sessions == 0

        for release in fake_upstream.releases.values():
            release.set()
        await asyncio.gather(*tasks[1:], replacement_task)
        assert app.state.chat_stream_capacity.active == 0
        assert fake_upstream.active == 0
        assert session_probe.open_sessions == 0
    finally:
        for release in fake_upstream.releases.values():
            release.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        await client.aclose()


class _Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self.chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_distinct_concurrent_posts_reach_ensure_run_without_global_admission_lock(
    monkeypatch, maker
):
    monkeypatch.setenv("CHAT_STREAM_ENABLED", "true")
    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    monkeypatch.setenv("CHAT_SVC_INTERNAL_TOKEN", "post-internal-token")
    monkeypatch.setenv("DEBUG", "true")
    get_settings.cache_clear()
    targets = await _seed_stream_turns(maker, 8)
    all_ensures_entered = asyncio.Event()
    release_ensures = asyncio.Event()
    ensure_calls = []
    upstream_requests: list[dict[str, object]] = []
    streams: list[_Chunks] = []

    async def ensure_run(chat, member_id: int, character_id: int, character_uid) -> str:
        ensure_calls.append((member_id, character_id, character_uid))
        if len(ensure_calls) == len(targets):
            all_ensures_entered.set()
        await release_ensures.wait()
        return f"post-run-{member_id}"

    async def chat_svc(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path.endswith("/messages:stream")
        body = json.loads(request.content)
        member_id = int(request.headers["x-user-id"])
        run_id = request.url.path.split("/runs/", 1)[1].split("/", 1)[0]
        assert run_id == f"post-run-{member_id}"
        assert request.headers["accept"] == "text/event-stream"
        assert request.headers["x-rqc-internal-token"] == "post-internal-token"
        upstream_requests.append(
            {"member_id": member_id, "run_id": run_id, "body": body}
        )
        stream = _Chunks(
            [
                f'id: 1\nevent: accepted\ndata: {{"generationJobId":"job-{member_id}",'
                f'"turnNo":1,"status":"accepted","attempt":1,'
                f'"executionMode":"inline"}}\n\n'.encode(),
                f'id: 2\nevent: output_ready\ndata: '
                f'{{"generationJobId":"job-{member_id}","turnNo":1,'
                f'"attempt":1,"segments":[{{"segmentId":"segment-1",'
                f'"text":"reply"}}]}}\n\n'.encode(),
            ]
        )
        streams.append(stream)
        return httpx.Response(
            200, headers={"Content-Type": "text/event-stream"}, stream=stream
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(chat_svc))
    upstream = ChatSvcUpstream(client, get_settings())
    monkeypatch.setattr(conversation_stream, "AsyncSessionLocal", maker)
    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run)
    app = create_app()
    app.state.clients = stub_clients(chat_stream=upstream)
    app.state.chat_stream_capacity = StreamCapacity(limit=len(targets))

    def member_from_test_header(request: Request):
        return int(request.headers["x-test-member"])

    app.dependency_overrides[get_stream_member_id] = member_from_test_header
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as platform_client:
            requests = [
                asyncio.create_task(
                    platform_client.post(
                        f"/api/v1/conversations/{handle}/messages:stream",
                        headers={"X-Test-Member": str(member_id)},
                        json={
                            "message": f"message-{index}",
                            "client_message_id": f"post-client-{index}",
                        },
                    )
                )
                for index, (member_id, handle, _) in enumerate(targets)
            ]
            # 전역 admission lock이 있으면 첫 ensure_run이 release를 기다리는 동안 나머지가
            # 영원히 못 들어오므로 상한이 얼마든 타임아웃이 난다 — 검출력은 상한 길이와 무관하다.
            # 1초는 8개 요청이 ASGI→DB→ensure_run까지 닿기엔 러너 부하에 따라 빠듯했다(ci run #38).
            await asyncio.wait_for(all_ensures_entered.wait(), timeout=10.0)
            assert {member_id for member_id, _, _ in ensure_calls} == {
                member_id for member_id, _, _ in targets
            }
            assert len({character_id for _, character_id, _ in ensure_calls}) == len(
                targets
            )
            release_ensures.set()
            responses = await asyncio.gather(*requests)
    finally:
        release_ensures.set()
        await client.aclose()

    assert [response.status_code for response in responses] == [200] * len(targets)
    assert len(ensure_calls) == len(targets)
    assert len(upstream_requests) == len(targets)
    assert {
        request["body"]["clientMessageId"] for request in upstream_requests
    } == {f"post-client-{index}" for index in range(len(targets))}
    assert all(stream.closed for stream in streams)


async def test_fake_stream_close_releases_active_count_before_iterator_collection():
    owner = _SharedFakeUpstream({'run-0': 1})
    stream = _CapacityStream(owner, 'run-0', asyncio.Event())
    iterator = stream.__aiter__()
    try:
        await anext(iterator)
        assert owner.active == 1
        await stream.aclose()
        assert stream.closed
        assert owner.active == 0
        await stream.aclose()
        assert owner.active == 0
    finally:
        await iterator.aclose()
    assert owner.active == 0
