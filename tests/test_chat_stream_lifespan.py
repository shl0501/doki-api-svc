from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main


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



class RecordingFinalizationWorker:
    def __init__(self, *args, **kwargs):
        pass
    def start(self):
        self.events.append('worker.start')
    async def stop(self):
        self.events.append('worker.stop')

class RecordingCapacity:
    instances: list["RecordingCapacity"] = []

    def __init__(self, limit: int, *, binding_wait_limit: int, preparing_limit, stream_limit, relay_limits, relay_process_max_bytes: int):
        self.limit = limit
        self.binding_wait_limit = binding_wait_limit
        type(self).instances.append(self)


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
        chat_rest_short_concurrency=8,
        chat_history_lookup_concurrency=8,
        chat_finalization_http_concurrency=4,
        chat_rest_max_waiters=32,
        chat_rest_wait_seconds=0.25,
        chat_rest_http_max_connections=20,
        chat_svc_turn_timeout_seconds=45.0,
        call_finalization_poll_seconds=1.0,
        chat_stream_http_max_connections=120,
        chat_stream_http_max_keepalive_connections=20,
        chat_stream_max_concurrent_streams=100,
        chat_stream_max_binding_waiters=32,
        chat_stream_bounded_relay_enabled=False,
        chat_stream_relay_process_max_bytes=8_388_608,
        # 로컬 관측 기능. lifespan 이 함께 다루므로 값이 있어야 한다.
        event_log_enabled=False,
        # 저작 오프닝 음성 리졸버도 lifespan 이 배선한다 — 미설정(빈 값)이면 네트워크 없이 잠잔다.
        voice_service_url="",
        voice_service_token="",
        # 결제는 꺼 둔다. 이 테스트가 보는 건 chat stream 자원의 수명 순서이고,
        # 켜면 클라이언트가 하나 더 생겨 아래 개수·순서 단언이 그쪽까지 떠안는다.
        # 결제 클라이언트의 수명은 아래 포트원 테스트가 따로 본다.
        portone_enabled=False,
        portone_timeout_seconds=30.0,
    )

    from app.config import Settings
    for name, value in Settings(_env_file=None).model_dump().items():
        if not hasattr(settings, name):
            setattr(settings, name, value)

    RecordingClient.instances.clear()
    RecordingUpstream.instances.clear()
    RecordingRest.instances.clear()
    RecordingCapacity.instances.clear()
    RecordingClient.close_error = None
    RecordingClient.events = events
    RecordingFinalizationWorker.events = events
    monkeypatch.setattr(main, "FinalizationWorker", RecordingFinalizationWorker, raising=False)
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
        "worker.start",
        "worker.stop",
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
    assert RecordingCapacity.instances[0].limit == 100
    assert RecordingCapacity.instances[0].binding_wait_limit == 32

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
    assert app.state.chat_stream_upstream is upstream
    assert app.state.chat_stream_capacity.limit == settings.chat_stream_max_concurrent_streams
    # 중계는 pass-through 라 복구 객체를 만들지 않는다.
    assert not hasattr(app.state, "chat_stream_recovery")
    assert upstream.client is client


@pytest.mark.parametrize(
    "failing_constructor",
    ["ChatSvcUpstream", "StreamCapacity"],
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
        "worker.start",
        "worker.stop",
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
        "worker.start",
        "worker.stop",
        "client.close",
        "transport.clear",
        "client.close",
        "engine.dispose",
    ]


def test_lifespan_closes_rest_client_when_rest_transport_construction_fails(monkeypatch):
    events=[]
    _install_lifecycle_doubles(monkeypatch,events)
    class BrokenRest:
        def __init__(self,*args,**kwargs):
            raise RuntimeError('rest construction failed')
    monkeypatch.setattr(main,'ChatSvcRest',BrokenRest)
    with pytest.raises(RuntimeError,match='rest construction failed'):
        with TestClient(main.create_app(),base_url='http://localhost'):
            pass
    assert events==['logging','transport.clear','client.close','engine.dispose']
def test_lifespan_opens_and_closes_a_separate_portone_client(monkeypatch):
    """결제 클라이언트는 chat-svc 풀과 따로 연다.

    승인 한 번이 길어야 30초라 타임아웃 성격이 전혀 다르고, 결제가 느릴 때 대화용
    커넥션을 잡아먹으면 안 된다.
    """
    events: list[str] = []
    settings = _install_lifecycle_doubles(monkeypatch, events)
    settings.portone_enabled = True
    settings.portone_timeout_seconds = 30.0

    app = main.create_app()
    with TestClient(app, base_url="http://localhost"):
        portone = app.state.portone_http
        assert portone in RecordingClient.instances

    # REST · 포트원 · SSE 셋이 각자 열리고 각자 닫힌다.
    assert len(RecordingClient.instances) == 3
    # chat-svc 쪽 타임아웃(3초·45초)이 아니라 결제 전용 값을 쓴다.
    assert portone.kwargs["timeout"] == 30.0
    assert all(c.closed for c in RecordingClient.instances)


def test_lifespan_skips_portone_client_when_payment_is_off(monkeypatch):
    """키가 없으면 아예 열지 않는다 — 쓰지도 않을 풀을 띄울 이유가 없다."""
    events: list[str] = []
    _install_lifecycle_doubles(monkeypatch, events)

    app = main.create_app()
    with TestClient(app, base_url="http://localhost"):
        assert app.state.portone_http is None
    assert len(RecordingClient.instances) == 2
