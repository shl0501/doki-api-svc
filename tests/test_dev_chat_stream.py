import gzip
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.requests import ClientDisconnect, Request

from app.api.routes import dev_chat
from app.api.deps import get_member_id_allow_dev
from app.api.schemas.dev_chat import DevChatStreamRequest
from app.config import get_settings
from app.main import create_app
from app.services.chat_stream.upstream import ChatSvcUpstream


class FragmentedSSEStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


def test_post_stream_relays_sse_bytes_and_trusted_headers(monkeypatch):
    """라우트가 빠지거나 SSE를 JSON으로 재직렬화하면 실패한다."""
    chunks = [
        b"id: 1\nevent: accepted\ndata: {\"jobId\":\"job_1\"}\n\n",
        b"event: draft_delta\ndata: {\"delta\":\"\xec\x95\x88\xeb\x85\x95\"}\n\n",
    ]
    upstream_stream = FragmentedSSEStream(chunks)
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["json"] = json.loads(request.content)
        return httpx.Response(
            200,
            headers={
                "Content-Type": "text/event-stream; charset=utf-8",
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
            stream=upstream_stream,
        )

    real_async_client = httpx.AsyncClient

    def async_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    monkeypatch.setenv("CHAT_SVC_INTERNAL_TOKEN", "internal-test-token")
    get_settings.cache_clear()
    monkeypatch.setattr(httpx, "AsyncClient", async_client_factory)

    app = create_app()
    app.dependency_overrides[get_member_id_allow_dev] = lambda: 42
    try:
        with TestClient(app, base_url="http://localhost") as client:
            response = client.post(
                "/api/v1/dev/chat/runs/run_1/messages:stream",
                json={
                    "userMessage": "안녕",
                    "clientMessageId": "client_1",
                    "ttsClientId": "ios_1",
                },
            )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/event-stream; charset=utf-8"
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert response.content == b"".join(chunks)
    assert captured["url"] == "http://chat-svc.test/v1/runs/run_1/messages:stream"
    assert captured["json"] == {
        "userMessage": "안녕",
        "clientMessageId": "client_1",
        "ttsClientId": "ios_1",
    }
    headers = captured["headers"]
    assert isinstance(headers, dict)
    assert headers["accept"] == "text/event-stream"
    assert headers["x-user-id"] == "42"
    assert headers["x-rqc-internal-token"] == "internal-test-token"
    assert headers["content-type"] == "application/json"
    assert upstream_stream.closed is True


def test_dev_proxy_reuses_lifespan_owned_upstream_client(monkeypatch):
    """진단 프록시가 스트림마다 HTTP client를 새로 만들면 실패한다."""
    upstream_stream = FragmentedSSEStream([b"event: accepted\ndata: {}\n\n"])
    created_clients: list[httpx.AsyncClient] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=upstream_stream,
        )

    real_async_client = httpx.AsyncClient

    def async_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        client = real_async_client(*args, **kwargs)
        created_clients.append(client)
        return client

    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    monkeypatch.setenv("CHAT_SVC_INTERNAL_TOKEN", "internal-test-token")
    get_settings.cache_clear()
    monkeypatch.setattr(httpx, "AsyncClient", async_client_factory)

    app = create_app()
    app.dependency_overrides[get_member_id_allow_dev] = lambda: 42
    try:
        with TestClient(app, base_url="http://localhost") as client:
            # lifespan 이 만드는 클라이언트(REST + SSE)까지가 기준선이다.
            # 스트림 요청이 이 수를 늘리면 프록시가 요청마다 만들고 있는 것이다.
            lifespan_owned = len(created_clients)
            response = client.post(
                "/api/v1/dev/chat/runs/run_1/messages:stream",
                json={
                    "userMessage": "안녕",
                    "clientMessageId": "client_1",
                },
            )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.content == upstream_stream.chunks[0]
    assert len(created_clients) == lifespan_owned


def test_get_events_forwards_last_event_id(monkeypatch):
    """재접속 프록시가 Last-Event-ID를 누락하면 실패한다."""
    upstream_stream = FragmentedSSEStream(
        [b'id: 8\nevent: output_ready\ndata: {"segments":[]}\n\n']
    )
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["last_event_id"] = request.headers.get("last-event-id")
        captured["member_id"] = request.headers.get("x-user-id")
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=upstream_stream,
        )

    real_async_client = httpx.AsyncClient

    def async_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    monkeypatch.setenv("CHAT_SVC_INTERNAL_TOKEN", "internal-test-token")
    get_settings.cache_clear()
    monkeypatch.setattr(httpx, "AsyncClient", async_client_factory)

    app = create_app()
    app.dependency_overrides[get_member_id_allow_dev] = lambda: 77
    try:
        with TestClient(app, base_url="http://localhost") as client:
            response = client.get(
                "/api/v1/dev/chat/runs/run_9/events",
                headers={"Last-Event-ID": "7"},
            )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert response.content == upstream_stream.chunks[0]
    assert captured == {
        "method": "GET",
        "url": "http://chat-svc.test/v1/runs/run_9/events",
        "last_event_id": "7",
        "member_id": "77",
    }
    assert upstream_stream.closed is True


def test_get_events_omits_missing_last_event_id(monkeypatch):
    """Last-Event-ID가 없으면 legacy upstream 요청 헤더도 없어야 한다."""
    upstream_stream = FragmentedSSEStream([b"event: output_ready\ndata: {}\n\n"])
    captured: dict[str, str | None] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["last_event_id"] = request.headers.get("last-event-id")
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=upstream_stream,
        )

    real_async_client = httpx.AsyncClient

    def async_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    monkeypatch.setenv("CHAT_SVC_INTERNAL_TOKEN", "internal-test-token")
    get_settings.cache_clear()
    monkeypatch.setattr(httpx, "AsyncClient", async_client_factory)

    app = create_app()
    app.dependency_overrides[get_member_id_allow_dev] = lambda: 77
    try:
        with TestClient(app, base_url="http://localhost") as client:
            response = client.get("/api/v1/dev/chat/runs/run_9/events")
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert captured["last_event_id"] is None
    assert upstream_stream.closed is True


def test_dev_stream_is_hidden_before_auth_in_production(monkeypatch):
    """개발 라우트가 운영에서 인증 오류로 존재를 드러내면 실패한다."""
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.setenv("JWT_SECRET", "production-test-secret-at-least-32-characters")
    monkeypatch.setenv("ALLOWED_HOSTS", "testserver")
    get_settings.cache_clear()

    try:
        app = create_app()
        with TestClient(app) as client:
            response = client.post(
                "/api/v1/dev/chat/runs/run_1/messages:stream",
                json={
                    "userMessage": "안녕",
                    "clientMessageId": "client_1",
                },
            )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 404


def test_upstream_json_error_is_passed_through_without_internal_headers(monkeypatch):
    """chat-svc 오류 상태·본문이 바뀌거나 내부 토큰이 노출되면 실패한다."""
    error_body = b'{"detail":{"code":"GENERATION_IN_PROGRESS"}}'
    upstream_stream = FragmentedSSEStream([error_body])

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            409,
            headers={
                "Content-Type": "application/json",
                "X-RQC-Internal-Token": "must-not-leak",
                "X-Request-Id": "request-visible-1",
            },
            stream=upstream_stream,
        )

    real_async_client = httpx.AsyncClient

    def async_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    monkeypatch.setenv("CHAT_SVC_INTERNAL_TOKEN", "internal-test-token")
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    get_settings.cache_clear()
    monkeypatch.setattr(httpx, "AsyncClient", async_client_factory)

    app = create_app()
    app.dependency_overrides[get_member_id_allow_dev] = lambda: 42
    try:
        with TestClient(app, base_url="http://localhost") as client:
            response = client.post(
                "/api/v1/dev/chat/runs/run_1/messages:stream",
                headers={"Origin": "http://localhost:3000"},
                json={
                    "userMessage": "다시 보내기",
                    "clientMessageId": "client_1",
                },
            )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 409
    assert response.headers["content-type"] == "application/json"
    assert response.headers["x-request-id"] == "request-visible-1"
    exposed_headers = {
        header.strip()
        for header in response.headers["access-control-expose-headers"].split(",")
    }
    assert "X-Request-Id" in exposed_headers
    assert "X-Chat-Turn-Id" in exposed_headers
    assert "x-rqc-internal-token" not in response.headers
    assert response.content == error_body
    assert upstream_stream.closed is True


def test_compressed_upstream_error_preserves_content_encoding(monkeypatch):
    """raw 압축 본문을 중계하면서 Content-Encoding을 누락하면 실패한다."""
    error_body = b'{"detail":{"code":"GENERATION_IN_PROGRESS"}}'
    upstream_stream = FragmentedSSEStream([gzip.compress(error_body)])

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            409,
            headers={
                "Content-Type": "application/json",
                "Content-Encoding": "gzip",
            },
            stream=upstream_stream,
        )

    real_async_client = httpx.AsyncClient

    def async_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    monkeypatch.setenv("CHAT_SVC_INTERNAL_TOKEN", "internal-test-token")
    get_settings.cache_clear()
    monkeypatch.setattr(httpx, "AsyncClient", async_client_factory)

    app = create_app()
    app.dependency_overrides[get_member_id_allow_dev] = lambda: 42
    try:
        with TestClient(app, base_url="http://localhost") as client:
            response = client.post(
                "/api/v1/dev/chat/runs/run_1/messages:stream",
                json={
                    "userMessage": "다시 보내기",
                    "clientMessageId": "client_1",
                },
            )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 409
    assert response.headers["content-encoding"] == "gzip"
    assert response.json()["detail"] == {"code": "GENERATION_IN_PROGRESS"}
    assert upstream_stream.closed is True


def test_browser_reconnect_preflight_allows_last_event_id(monkeypatch):
    """브라우저 재접속의 Last-Event-ID preflight가 거부되면 실패한다."""
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:3000")
    get_settings.cache_clear()

    try:
        app = create_app()
        with TestClient(app, base_url="http://localhost") as client:
            response = client.options(
                "/api/v1/dev/chat/runs/run_1/events",
                headers={
                    "Origin": "http://localhost:3000",
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "last-event-id",
                },
            )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    allowed_headers = {
        header.strip().lower()
        for header in response.headers["access-control-allow-headers"].split(",")
    }
    assert {"last-event-id"} <= allowed_headers


def test_upstream_connect_failure_returns_502_and_closes_client(monkeypatch):
    """upstream 연결 실패가 500으로 새거나 HTTP client를 누수하면 실패한다."""

    class FailingClient:
        def __init__(self, *args, **kwargs):
            self.closed = False

        def build_request(self, method, url, **kwargs):
            return httpx.Request(method, url, **kwargs)

        async def send(self, request, *, stream):
            raise httpx.ConnectError("chat-svc unavailable", request=request)

        async def aclose(self):
            self.closed = True

    failing_client = FailingClient()
    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    monkeypatch.setenv("CHAT_SVC_INTERNAL_TOKEN", "internal-test-token")
    get_settings.cache_clear()
    monkeypatch.setattr(httpx, "AsyncClient", lambda *args, **kwargs: failing_client)

    app = create_app()
    app.dependency_overrides[get_member_id_allow_dev] = lambda: 42
    try:
        with TestClient(app, base_url="http://localhost", raise_server_exceptions=False) as client:
            response = client.post(
                "/api/v1/dev/chat/runs/run_1/messages:stream",
                json={
                    "userMessage": "안녕",
                    "clientMessageId": "client_1",
                },
            )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 502
    assert response.json()["detail"] == "chat-svc stream unavailable"
    assert failing_client.closed is True


def test_run_id_reserved_characters_stay_in_one_upstream_path_segment(monkeypatch):
    """run_id의 예약 문자가 upstream query나 fragment로 해석되면 실패한다."""
    captured: dict[str, str] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=FragmentedSSEStream(
                [b'event: failed\ndata: {"code":"TEST"}\n\n']
            ),
        )

    real_async_client = httpx.AsyncClient

    def async_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    monkeypatch.setenv("CHAT_SVC_INTERNAL_TOKEN", "internal-test-token")
    get_settings.cache_clear()
    monkeypatch.setattr(httpx, "AsyncClient", async_client_factory)

    app = create_app()
    app.dependency_overrides[get_member_id_allow_dev] = lambda: 42
    try:
        with TestClient(app, base_url="http://localhost") as client:
            response = client.post(
                "/api/v1/dev/chat/runs/run_%3Fpart/messages:stream",
                json={
                    "userMessage": "안녕",
                    "clientMessageId": "client_1",
                },
            )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 200
    assert captured["url"] == (
        "http://chat-svc.test/v1/runs/run_%3Fpart/messages:stream"
    )


async def test_response_start_disconnect_closes_upstream_before_iteration(monkeypatch):
    """downstream이 response start에서 끊겨도 upstream 자원이 닫혀야 한다."""
    upstream_stream = FragmentedSSEStream(
        [b'event: output_ready\ndata: {"segments":[]}\n\n']
    )
    captured: dict[str, httpx.AsyncClient] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=upstream_stream,
        )

    real_async_client = httpx.AsyncClient

    def async_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        client = real_async_client(*args, **kwargs)
        captured["client"] = client
        return client

    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    monkeypatch.setenv("CHAT_SVC_INTERNAL_TOKEN", "internal-test-token")
    get_settings.cache_clear()
    monkeypatch.setattr(httpx, "AsyncClient", async_client_factory)

    shared_client = None
    try:
        shared_client = httpx.AsyncClient()
        request = Request(
            {
                "type": "http",
                "app": SimpleNamespace(
                    state=SimpleNamespace(
                        clients=SimpleNamespace(
                            chat_stream=ChatSvcUpstream(shared_client, get_settings())
                        )
                    )
                ),
            }
        )
        response = await dev_chat.stream_message(
            request,
            "run_1",
            DevChatStreamRequest(
                userMessage="안녕",
                clientMessageId="client_1",
            ),
            member_id=42,
        )

        async def receive():
            return {"type": "http.disconnect"}

        async def send(message):
            raise OSError("downstream closed before body iteration")

        with pytest.raises(ClientDisconnect):
            await response(
                {"type": "http", "asgi": {"spec_version": "2.4"}},
                receive,
                send,
            )
        client_is_open_after_response = captured["client"].is_closed is False
    finally:
        if shared_client is not None:
            await shared_client.aclose()
        get_settings.cache_clear()

    assert upstream_stream.closed is True
    assert client_is_open_after_response is True


def test_whitespace_message_is_rejected_before_upstream(monkeypatch):
    """chat-svc와 같은 trim·길이 검증을 Platform 경계에서도 적용한다."""
    monkeypatch.setenv("CHAT_SVC_BASE_URL", "http://chat-svc.test")
    get_settings.cache_clear()

    upstream_called = False

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal upstream_called
        upstream_called = True
        raise AssertionError("invalid body must not reach chat-svc")

    real_async_client = httpx.AsyncClient

    def async_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", async_client_factory)
    app = create_app()
    app.dependency_overrides[get_member_id_allow_dev] = lambda: 42
    try:
        with TestClient(app, base_url="http://localhost", raise_server_exceptions=False) as client:
            response = client.post(
                "/api/v1/dev/chat/runs/run_1/messages:stream",
                json={
                    "userMessage": "   ",
                    "clientMessageId": "client_1",
                },
            )
    finally:
        get_settings.cache_clear()

    assert response.status_code == 422
    assert upstream_called is False
