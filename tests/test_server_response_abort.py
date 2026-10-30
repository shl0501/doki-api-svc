import asyncio

import pytest
import uvicorn
from uvicorn.server import ServerState


class BufferedTransport(asyncio.Transport):
    def __init__(self, protocol):
        self.protocol = protocol
        self.aborted = 0
        self.closed = 0
        self.lost = asyncio.Event()
        self.buffer = bytearray()

    def get_extra_info(self, name, default=None):
        return default

    def is_closing(self):
        return bool(self.aborted or self.closed)

    def write(self, data):
        self.buffer.extend(data)

    def close(self):
        self.closed += 1  # A graceful close deliberately does not drain this buffer.

    def abort(self):
        self.aborted += 1
        self.buffer.clear()
        self.protocol.connection_lost(None)
        self.lost.set()

    def pause_reading(self):
        pass

    def resume_reading(self):
        pass


@pytest.mark.parametrize("parser", ["h11", "httptools"])
async def test_production_protocol_abort_discards_buffer_and_fences_finished_request(parser):
    from app.server_protocol import BoundedH11Protocol, BoundedHttpToolsProtocol

    protocol_class = BoundedH11Protocol if parser == "h11" else BoundedHttpToolsProtocol
    if protocol_class is None:
        pytest.skip("optional httptools is not installed")
    callbacks = []
    scopes = []
    first_done = asyncio.Event()
    second_started = asyncio.Event()
    finish_second = asyncio.Event()

    async def app(scope, receive, send):
        scopes.append(scope)
        callbacks.append(scope["extensions"]["rqc.response_abort"]["abort"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        if len(callbacks) == 1:
            await send({"type": "http.response.body", "body": b"first"})
            first_done.set()
        else:
            second_started.set()
            await finish_second.wait()

    state = ServerState()
    protocol = protocol_class(uvicorn.Config(app, lifespan="off", log_config=None), state, {})
    transport = BufferedTransport(protocol)
    protocol.connection_made(transport)
    protocol.data_received(b"GET /first HTTP/1.1\r\nHost: localhost\r\n\r\n")
    await asyncio.wait_for(first_done.wait(), 5)
    await asyncio.sleep(0)
    assert "rqc.response_abort" not in scopes[0]["extensions"]
    assert callbacks[0]() is False
    assert transport.aborted == 0
    protocol.data_received(b"GET /second HTTP/1.1\r\nHost: localhost\r\n\r\n")
    await asyncio.wait_for(second_started.wait(), 5)
    assert callbacks[0]() is False
    assert transport.buffer
    assert callbacks[1]() is True
    assert transport.aborted == 1 and not transport.buffer
    assert protocol not in state.connections
    assert callbacks[1]() is False
    finish_second.set()
    await asyncio.gather(*state.tasks)
    assert "rqc.response_abort" not in scopes[1]["extensions"]


def test_server_auto_parser_preserves_uvicorn_preference():
    from app.server_protocol import BoundedH11Protocol, BoundedHttpToolsProtocol, auto_protocol

    assert auto_protocol() is (BoundedHttpToolsProtocol or BoundedH11Protocol)


@pytest.mark.parametrize("parser", ["h11", "httptools"])
@pytest.mark.parametrize("blocked_phase", ["start", "body", "final"])
async def test_complete_app_timeout_aborts_production_transport(parser, blocked_phase):
    from app.main import create_app
    from app.server_protocol import BoundedH11Protocol, BoundedHttpToolsProtocol
    from app.services.chat_stream.capacity import StreamCapacity
    from app.services.chat_stream.relay_observer import RelayLimits
    from app.services.chat_stream.upstream import ManagedStreamingResponse

    protocol_class = BoundedH11Protocol if parser == "h11" else BoundedHttpToolsProtocol
    if protocol_class is None:
        pytest.skip("optional httptools is not installed")
    app = create_app()
    capacity = StreamCapacity(1, relay_limits=RelayLimits(send_timeout_seconds=0.01))
    closed = asyncio.Event()

    @app.get("/blocked")
    async def endpoint():
        lease = await capacity.acquire()
        async def source():
            try:
                yield b"synthetic-one"
                if blocked_phase == "body":
                    yield b"synthetic-two"
            finally:
                closed.set()
        return ManagedStreamingResponse(source(), media_type="text/event-stream",
            relay_observer=lease.relay_observer(), close_callbacks=[lease.aclose])

    state = ServerState()
    protocol = protocol_class(uvicorn.Config(app, lifespan="off", log_config=None), state, {})
    class StalledTransport(BufferedTransport):
        def write(self, data):
            super().write(data)
            if b"synthetic-one" in data:
                self.protocol.pause_writing()
    transport = StalledTransport(protocol)
    protocol.connection_made(transport)
    if blocked_phase == "start":
        protocol.pause_writing()
    protocol.data_received(b"GET /blocked HTTP/1.1\r\nHost: localhost\r\n\r\n")
    # 상한은 '언젠가 abort 된다'의 안전망이다 — 느린 러너에서 첫 요청 준비만으로 0.5초를 넘긴 적이 있다(2026-09-17).
    await asyncio.wait_for(asyncio.gather(*state.tasks), 5)
    assert transport.aborted == 1, "graceful close retained the stalled TCP buffer"
    assert transport.lost.is_set() and not transport.buffer
    assert capacity.request_owners == 0
    assert capacity.snapshot()["relay_retained_bytes"] == 0
    assert protocol not in state.connections
    if blocked_phase != "start":
        assert closed.is_set()


def test_server_entrypoint_keeps_app_host_port_and_auto_defaults(monkeypatch):
    import sys
    from app import server
    from app.server_protocol import auto_protocol

    calls = []
    monkeypatch.setattr(sys, "argv", ["app.server"])
    monkeypatch.setattr(server.uvicorn, "run", lambda *args, **kwargs: calls.append((args, kwargs)))
    server.main()
    assert calls == [(("app.main:app",), {"host": "0.0.0.0", "port": 8000,
        "reload": False, "workers": None, "http": auto_protocol(),
        # uvicorn 자체 기본값과 같다 — 설정으로 뺐을 뿐 동작은 그대로다.
        "proxy_headers": True, "forwarded_allow_ips": "127.0.0.1",
        "timeout_keep_alive": 5,
        # 종료 사다리의 첫 칸: 15 < 감독자 20 < 배포 계약 stop_timeout 30
        "timeout_graceful_shutdown": 15})]


def test_server_entrypoint_passes_proxy_settings(monkeypatch):
    import sys
    from app import server
    from app.config import get_settings

    settings = get_settings()
    monkeypatch.setattr(settings, "server_proxy_headers", False)
    monkeypatch.setattr(settings, "server_forwarded_allow_ips", "10.0.0.0/8")
    monkeypatch.setattr(settings, "server_keep_alive_timeout_seconds", 75)
    calls = []
    monkeypatch.setattr(sys, "argv", ["app.server"])
    monkeypatch.setattr(server.uvicorn, "run", lambda *args, **kwargs: calls.append(kwargs))

    server.main()

    assert calls[0]["proxy_headers"] is False
    assert calls[0]["forwarded_allow_ips"] == "10.0.0.0/8"
    assert calls[0]["timeout_keep_alive"] == 75


def test_server_auto_falls_back_without_optional_parser(monkeypatch):
    from app import server_protocol

    monkeypatch.setattr(server_protocol, "BoundedHttpToolsProtocol", None)
    assert server_protocol.auto_protocol() is server_protocol.BoundedH11Protocol
