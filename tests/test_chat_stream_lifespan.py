import logging
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.services.chat_stream.types import ParsedSSEFrame


SESSION_FACTORY = object()


async def _frame_handler(*args, **kwargs):
    return False


FRAME_HANDLER = _frame_handler
FRAME = ParsedSSEFrame(
    raw=b"event: accepted\ndata: {}\n\n",
    event="accepted",
    event_id=1,
    data={},
)


class RecordingClient:
    instances: list["RecordingClient"] = []
    close_error: BaseException | None = None

    def __init__(self, *args, **kwargs):
        self.kwargs = kwargs
        self.closed = False
        type(self).instances.append(self)

    async def aclose(self) -> None:
        self.closed = True
        self.events.append("client.close")
        if self.close_error is not None:
            raise self.close_error


class RecordingUpstream:
    instances: list["RecordingUpstream"] = []

    def __init__(self, client, settings):
        self.client = client
        self.settings = settings
        type(self).instances.append(self)


class RecordingRest:
    instances: list["RecordingRest"] = []

    def __init__(self, client, settings):
        self.client = client
        self.settings = settings
        type(self).instances.append(self)


#: lifespan 이 `chat_svc.set_transport` 를 부른 값들 — 기동 때 전송, 종료 때 None.
TRANSPORT_CALLS: list[object] = []


class RecordingCapacity:
    instances: list["RecordingCapacity"] = []

    def __init__(self, limit: int):
        self.limit = limit
        type(self).instances.append(self)


class RecordingRecovery:
    instances: list["RecordingRecovery"] = []
    start_error: BaseException | None = None

    def __init__(self, *, session_factory, upstream, frame_handler, settings_factory=None):
        self.session_factory = session_factory
        self.upstream = upstream
        self.frame_handler = frame_handler
        self.settings_factory = settings_factory
        self.events = RecordingClient.events
        type(self).instances.append(self)

    async def start_unfinished(self) -> None:
        self.events.append("recovery.start")
        if self.start_error is not None:
            raise self.start_error

    async def shutdown(self) -> None:
        self.events.append("recovery.shutdown")


class RecordingObservabilityEvents:
    """관측 기록 워커 대역. 이 테스트가 보는 건 chat stream 자원의 수명 순서라
    기록 워커는 아무 흔적도 남기지 않아야 한다."""

    def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass


class RecordingAiLog:
    def install(self) -> None:
        pass


class RecordingEngine:
    def __init__(self, events: list[str]):
        self.events = events

    async def dispose(self) -> None:
        self.events.append("engine.dispose")


def _install_lifecycle_doubles(monkeypatch, events: list[str]) -> SimpleNamespace:
    settings = SimpleNamespace(
        app_name="test-app",
        debug=True,
        allowed_host_list=[],
        cors_origin_list=[],
        chat_svc_timeout_seconds=3.0,
        chat_svc_turn_timeout_seconds=45.0,
        chat_stream_http_max_connections=120,
        chat_stream_http_max_keepalive_connections=20,
        chat_stream_max_concurrent_streams=100,
        chat_stream_max_concurrent_recoveries=20,
        # 로컬 관측 기능. lifespan 이 함께 다루므로 값이 있어야 한다.
        event_log_enabled=False,
    )

    RecordingClient.instances.clear()
    RecordingUpstream.instances.clear()
    RecordingRest.instances.clear()
    RecordingCapacity.instances.clear()
    RecordingRecovery.instances.clear()
    RecordingRecovery.start_error = None
    RecordingClient.close_error = None
    RecordingClient.events = events
    TRANSPORT_CALLS.clear()

    def record_set_transport(value):
        TRANSPORT_CALLS.append(value)
        events.append("transport.set" if value is not None else "transport.clear")

    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "httpx", httpx, raising=False)
    monkeypatch.setattr(httpx, "AsyncClient", RecordingClient)
    monkeypatch.setattr(main, "ChatSvcRest", RecordingRest, raising=False)
    monkeypatch.setattr(main.chat_svc, "set_transport", record_set_transport)
    monkeypatch.setattr(main, "ChatSvcUpstream", RecordingUpstream, raising=False)
    monkeypatch.setattr(main, "StreamCapacity", RecordingCapacity, raising=False)
    monkeypatch.setattr(main, "ChatStreamRecovery", RecordingRecovery, raising=False)
    monkeypatch.setattr(main, "AsyncSessionLocal", SESSION_FACTORY, raising=False)
    monkeypatch.setattr(main, "apply_stream_frame", FRAME_HANDLER, raising=False)
    monkeypatch.setattr(main, "events", RecordingObservabilityEvents())
    monkeypatch.setattr(main, "ai_log", RecordingAiLog())
    monkeypatch.setattr(main, "engine", RecordingEngine(events))
    monkeypatch.setattr(main, "configure_logging", lambda debug: events.append("logging"))
    return settings


def test_lifespan_constructs_shared_resources_and_closes_in_order(monkeypatch):
    events: list[str] = []
    settings = _install_lifecycle_doubles(monkeypatch, events)

    app = main.create_app()
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/health3").json() == {"status": "ok"}

    assert events == [
        "logging",
        "transport.set",
        "recovery.start",
        "recovery.shutdown",
        "client.close",
        "transport.clear",
        "client.close",
        "engine.dispose",
    ]
    # REST 용(먼저)과 SSE 용(나중) — 풀·타임아웃 성격이 달라 나눠 갖는다.
    assert len(RecordingClient.instances) == 2
    assert len(RecordingUpstream.instances) == 1
    assert len(RecordingRest.instances) == 1
    assert len(RecordingCapacity.instances) == 1
    assert len(RecordingRecovery.instances) == 1

    rest_client = RecordingClient.instances[0]
    assert rest_client.kwargs["timeout"] == settings.chat_svc_timeout_seconds
    rest_limits = rest_client.kwargs["limits"]
    assert isinstance(rest_limits, httpx.Limits)
    assert rest_limits.max_connections == 20
    assert rest_limits.max_keepalive_connections == 10

    rest = RecordingRest.instances[0]
    assert rest.client is rest_client
    # 기동 때 전송을 꽂고, 종료 때 None 으로 뽑는다.
    assert TRANSPORT_CALLS == [rest, None]

    client = RecordingClient.instances[1]
    limits = client.kwargs["limits"]
    assert isinstance(limits, httpx.Limits)
    assert limits.max_connections == settings.chat_stream_http_max_connections
    assert (
        limits.max_keepalive_connections
        == settings.chat_stream_http_max_keepalive_connections
    )
    timeout = client.kwargs["timeout"]
    assert isinstance(timeout, httpx.Timeout)
    assert timeout.read is None
    assert timeout.connect == settings.chat_svc_turn_timeout_seconds

    upstream = RecordingUpstream.instances[0]
    recovery = RecordingRecovery.instances[0]
    assert app.state.chat_stream_upstream is upstream
    assert app.state.chat_stream_capacity.limit == settings.chat_stream_max_concurrent_streams
    assert app.state.chat_stream_recovery is recovery
    assert upstream.client is client
    assert recovery.upstream is upstream
    assert recovery.session_factory is SESSION_FACTORY


def test_lifespan_binds_session_factory_before_recovery_calls_frame_handler(monkeypatch):
    events: list[str] = []
    _install_lifecycle_doubles(monkeypatch, events)
    persistence_calls: list[tuple[object, str, ParsedSSEFrame]] = []

    async def record_persistence(session_factory, turn_id, frame):
        persistence_calls.append((session_factory, turn_id, frame))
        return True

    class CallbackRecovery:
        def __init__(self, *, session_factory, upstream, frame_handler):
            self.session_factory = session_factory
            self.upstream = upstream
            self.frame_handler = frame_handler

        async def start_unfinished(self):
            await self.frame_handler("turn-1", FRAME)

        async def shutdown(self):
            return None

    monkeypatch.setattr(main, "ChatStreamRecovery", CallbackRecovery)
    monkeypatch.setattr(main, "apply_stream_frame", record_persistence)

    app = main.create_app()
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/health3").json() == {"status": "ok"}

    assert persistence_calls == [(SESSION_FACTORY, "turn-1", FRAME)]


@pytest.mark.parametrize(
    "failing_constructor",
    ["ChatSvcUpstream", "StreamCapacity", "ChatStreamRecovery"],
)
def test_lifespan_cleans_up_when_resource_construction_fails(monkeypatch, failing_constructor):
    events: list[str] = []
    _install_lifecycle_doubles(monkeypatch, events)

    class FailingConstructor:
        def __init__(self, *args, **kwargs):
            raise RuntimeError(f"{failing_constructor} failed")

    monkeypatch.setattr(main, failing_constructor, FailingConstructor)

    with pytest.raises(RuntimeError, match=f"{failing_constructor} failed"):
        with TestClient(main.create_app(), base_url="http://localhost"):
            pass

    assert events == [
        "logging",
        "transport.set",
        "client.close",
        "transport.clear",
        "client.close",
        "engine.dispose",
    ]


def test_lifespan_disposes_engine_when_partial_client_cleanup_fails(monkeypatch):
    events: list[str] = []
    _install_lifecycle_doubles(monkeypatch, events)

    class FailingConstructor:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("upstream construction failed")

    monkeypatch.setattr(main, "ChatSvcUpstream", FailingConstructor)
    RecordingClient.close_error = RuntimeError("client close failed")

    with pytest.raises(RuntimeError, match="client close failed"):
        with TestClient(main.create_app(), base_url="http://localhost"):
            pass

    assert events == [
        "logging",
        "transport.set",
        "client.close",
        "transport.clear",
        "client.close",
        "engine.dispose",
    ]


def test_startup_recovery_failure_is_logged_and_health_still_serves(monkeypatch, caplog):
    events: list[str] = []
    _install_lifecycle_doubles(monkeypatch, events)
    RecordingRecovery.start_error = RuntimeError("scan unavailable")
    caplog.set_level(logging.ERROR, logger="app.main")

    try:
        app = main.create_app()
        with TestClient(app, base_url="http://localhost") as client:
            response = client.get("/health3")
    finally:
        RecordingRecovery.start_error = None

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert any(
        "chat stream recovery startup failed" in record.getMessage()
        for record in caplog.records
    )
