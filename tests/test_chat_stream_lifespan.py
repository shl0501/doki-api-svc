"""앱 lifespan — 외부 클라이언트를 진입점에서 만들고 워커가 멈춘 뒤 닫는다(ADR-0035 X3).

클라이언트는 실제 `open_clients` 로 만든다(요청은 보내지 않는다). 그래서 설정한 풀 크기가
**실제 전송의 풀**에 실렸는지까지 본다 — httpx 는 transport 를 받으면 클라이언트의
`limits` 를 버리므로, 넘긴 인자만 보는 단언으로는 이 어긋남을 잡지 못했다.
"""

import contextlib
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.clients import (
    CHAT_ASIDE_TIMEOUT_SECONDS,
    CHAT_RECOVERY_BATCH_TIMEOUT_SECONDS,
    open_clients,
)


class RecordingFinalizationWorker:
    instances: list["RecordingFinalizationWorker"] = []

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        type(self).instances.append(self)

    def start(self):
        self.events.append("worker.start")

    async def stop(self):
        self.events.append("worker.stop")


class RecordingCapacity:
    instances: list["RecordingCapacity"] = []

    def __init__(self, limit: int, *, preparing_limit, stream_limit, relay_limits, relay_process_max_bytes: int):
        self.limit = limit
        type(self).instances.append(self)


class RecordingObservabilityEvents:
    """관측 기록 워커 대역. 이 테스트가 보는 건 클라이언트의 수명 순서라 흔적을 남기지 않는다."""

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


#: lifespan 이 연 묶음. 닫힌 뒤에도 무엇을 열었는지 본다.
OPENED: list[object] = []


def _settings(**overrides) -> SimpleNamespace:
    from app.config import Settings

    real = Settings(_env_file=None, debug=True, app_env="local")
    settings = SimpleNamespace(**real.model_dump())
    for name in dir(type(real)):
        if isinstance(getattr(type(real), name, None), property):
            setattr(settings, name, getattr(real, name))
    values = dict(
        app_name="test-app",
        debug=True,
        allowed_host_list=[],
        cors_origin_list=[],
        chat_svc_timeout_seconds=3.0,
        chat_svc_turn_timeout_seconds=45.0,
        chat_rest_short_concurrency=8,
        chat_history_lookup_concurrency=8,
        chat_finalization_http_concurrency=4,
        chat_rest_max_waiters=32,
        chat_rest_wait_seconds=0.25,
        chat_rest_http_max_connections=20,
        chat_rest_http_max_keepalive_connections=10,
        call_finalization_poll_seconds=1.0,
        chat_stream_http_max_connections=120,
        chat_stream_http_max_keepalive_connections=20,
        chat_stream_max_concurrent_streams=100,
        chat_stream_bounded_relay_enabled=False,
        chat_stream_relay_process_max_bytes=8_388_608,
        event_log_enabled=False,
        voice_service_url="",
        voice_service_token="",
        portone_enabled=False,
        commerce_ready=False,
        portone_timeout_seconds=30.0,
        paypal_timeout_seconds=20.0,
        voice_asset_timeout_seconds=7.0,
    )
    values.update(overrides)
    for name, value in values.items():
        setattr(settings, name, value)
    return settings


def _install_lifecycle_doubles(monkeypatch, events: list[str], **overrides) -> SimpleNamespace:
    settings = _settings(**overrides)
    RecordingFinalizationWorker.instances.clear()
    RecordingFinalizationWorker.events = events
    RecordingCapacity.instances.clear()
    OPENED.clear()

    @contextlib.asynccontextmanager
    async def recording_open_clients(s, **kwargs):
        async with open_clients(s, **kwargs) as clients:
            OPENED.append(clients)
            events.append("clients.open")
            try:
                yield clients
            finally:
                events.append("clients.close")

    monkeypatch.setattr(main, "open_clients", recording_open_clients)
    monkeypatch.setattr(main, "FinalizationWorker", RecordingFinalizationWorker)
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(main, "StreamCapacity", RecordingCapacity)
    monkeypatch.setattr(main, "events", RecordingObservabilityEvents())
    monkeypatch.setattr(main, "ai_log", RecordingAiLog())
    monkeypatch.setattr(main, "engine", RecordingEngine(events))
    monkeypatch.setattr(main, "configure_logging", lambda debug: events.append("logging"))
    return settings


def _pool(client: httpx.AsyncClient):
    return client._transport._pool


def test_lifespan_opens_clients_before_workers_and_closes_them_after(monkeypatch):
    events: list[str] = []
    settings = _install_lifecycle_doubles(monkeypatch, events)

    app = main.create_app()
    with TestClient(app, base_url="http://localhost") as client:
        assert client.get("/health3").json() == {"status": "ok"}
        clients = app.state.clients
        chat = clients.chat
        rest_clients = [chat.lookup._client, chat.turn._client, chat.aside._client, chat.recovery._client]
        stream_client = clients.chat_stream._client

        # 시한은 클라이언트를 만들 때 싣는다 — 같은 상대라도 시한마다 클라이언트가 하나다.
        assert [c.timeout.read for c in rest_clients] == [
            settings.chat_svc_timeout_seconds,
            settings.chat_svc_turn_timeout_seconds,
            CHAT_ASIDE_TIMEOUT_SECONDS,
            CHAT_RECOVERY_BATCH_TIMEOUT_SECONDS,
        ]
        assert clients.voice._client.timeout.read == settings.voice_asset_timeout_seconds
        # 넷과 voice-svc 재생은 전송(연결 풀) 하나를 함께 쓴다 — 풀 크기는 설정 그대로다.
        transports = {id(c._transport) for c in rest_clients + [clients.voice._client]}
        assert len(transports) == 1
        assert _pool(chat.lookup._client)._max_connections == 20
        assert _pool(chat.lookup._client)._max_keepalive_connections == 10

        # SSE 는 따로 연 풀이고 read 시한이 없다.
        assert stream_client._transport is not chat.lookup._client._transport
        assert _pool(stream_client)._max_connections == settings.chat_stream_http_max_connections
        assert (
            _pool(stream_client)._max_keepalive_connections
            == settings.chat_stream_http_max_keepalive_connections
        )
        assert stream_client.timeout.read is None
        assert stream_client.timeout.connect == settings.chat_svc_turn_timeout_seconds

        # 정산 워커는 진입점이 만든 chat-svc 묶음을 받는다.
        worker = RecordingFinalizationWorker.instances[0]
        assert worker.args[1] is chat
        assert app.state.chat_stream_capacity.limit == settings.chat_stream_max_concurrent_streams
        assert not hasattr(app.state, "chat_stream_upstream")

    assert events == [
        "logging",
        "clients.open",
        "worker.start",
        "worker.stop",
        "clients.close",
        "engine.dispose",
    ]
    assert all(c.is_closed for c in rest_clients + [stream_client])


def test_lifespan_cleans_up_when_resource_construction_fails(monkeypatch):
    events: list[str] = []
    _install_lifecycle_doubles(monkeypatch, events)

    class FailingConstructor:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("StreamCapacity failed")

    monkeypatch.setattr(main, "StreamCapacity", FailingConstructor)

    with pytest.raises(RuntimeError, match="StreamCapacity failed"):
        with TestClient(main.create_app(), base_url="http://localhost"):
            pass

    assert events == [
        "logging",
        "clients.open",
        "worker.start",
        "worker.stop",
        "clients.close",
        "engine.dispose",
    ]
    assert OPENED[0].chat.lookup._client.is_closed


def test_lifespan_disposes_engine_when_client_cleanup_fails(monkeypatch):
    events: list[str] = []
    _install_lifecycle_doubles(monkeypatch, events)

    @contextlib.asynccontextmanager
    async def failing_close(s, **kwargs):
        events.append("clients.open")
        yield SimpleNamespace(
            chat=object(), chat_stream=None, portone=None, paypal=None,
            payment_email=None, google_play=None,
        )
        raise RuntimeError("client close failed")

    monkeypatch.setattr(main, "open_clients", failing_close)

    with pytest.raises(RuntimeError, match="client close failed"):
        with TestClient(main.create_app(), base_url="http://localhost"):
            pass

    # 닫기가 실패해도 엔진은 내린다.
    assert events == [
        "logging",
        "clients.open",
        "worker.start",
        "worker.stop",
        "engine.dispose",
    ]


def test_payment_clients_use_their_own_pool(monkeypatch):
    """결제 클라이언트는 chat-svc 풀과 따로 연다.

    승인 한 번이 길어야 30초라 시한 성격이 다르고, 결제가 느릴 때 대화용 연결을 잡아먹으면
    안 된다. 포트원·페이팔은 시한만 다르고 풀은 함께 쓴다.
    """
    events: list[str] = []
    settings = _install_lifecycle_doubles(monkeypatch, events)

    app = main.create_app()
    with TestClient(app, base_url="http://localhost"):
        clients = app.state.clients
        portone = clients.portone._client
        paypal = clients.paypal._client
        assert portone.timeout.read == settings.portone_timeout_seconds
        assert paypal.timeout.read == settings.paypal_timeout_seconds
        assert portone._transport is paypal._transport
        assert portone._transport is not clients.chat.lookup._client._transport
        assert _pool(portone)._max_connections == settings.portone_http_max_connections
    assert portone.is_closed and paypal.is_closed
