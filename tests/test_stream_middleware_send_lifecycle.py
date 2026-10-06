import asyncio

import pytest

from app.main import create_app
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.relay_observer import RelayLimits
from app.services.chat_stream.upstream import ManagedStreamingResponse


@pytest.mark.parametrize("spec_version", ["2.0", "2.4"])
@pytest.mark.parametrize("blocked_phase", ["start", "body", "final"])
async def test_complete_middleware_stack_bounds_actual_send_without_disconnect(blocked_phase, spec_version, monkeypatch):
    from app.config import get_settings
    settings = get_settings()
    monkeypatch.setattr(settings, "cors_origins", "http://localhost:3000")
    monkeypatch.setattr(settings, "allowed_hosts", "localhost")
    app = create_app()
    # 전체 스택 가드: 로깅·보안헤더·클라이언트플랫폼·접속지역·신뢰호스트·CORS 여섯이 모두
    # 걸린 채로 send 경계를 검증한다. 미들웨어를 더하거나 뺐다면 이 수를 갱신한다.
    assert len(app.user_middleware) == 6
    capacity = StreamCapacity(1, relay_limits=RelayLimits(send_timeout_seconds=0.02))
    entered = asyncio.Event()
    closed = asyncio.Event()
    owner_during_send = []

    async def source():
        try:
            yield b"data: synthetic\n\n"
            if blocked_phase != "final":
                await asyncio.Event().wait()
        finally:
            closed.set()

    @app.get("/send-lifecycle-test")
    async def endpoint():
        lease = await capacity.acquire()
        return ManagedStreamingResponse(source(), media_type="text/event-stream",
            relay_observer=lease.relay_observer(), close_callbacks=[lease.aclose])

    async def receive():
        await asyncio.Event().wait()

    async def send(message):
        phase = ("start" if message["type"] == "http.response.start"
                 else "body" if message.get("more_body") else "final")
        if phase == blocked_phase:
            owner_during_send.append(capacity.active)
            entered.set()
            await asyncio.Event().wait()

    scope = {"type": "http", "asgi": {"version": "3.0", "spec_version": spec_version},
        "http_version": "1.1", "method": "GET", "scheme": "http",
        "path": "/send-lifecycle-test", "raw_path": b"/send-lifecycle-test",
        "query_string": b"", "headers": [(b"host", b"localhost"), (b"origin", b"http://localhost:3000")],
        "client": ("127.0.0.1", 1234), "server": ("localhost", 80)}
    task = asyncio.create_task(app(scope, receive, send))
    await asyncio.wait_for(entered.wait(), 5)
    done, _ = await asyncio.wait({task}, timeout=0.3)
    if not done:
        task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert done, "actual socket send escaped the relay deadline through middleware"
    assert owner_during_send == [1]
    assert capacity.active == 0
    assert capacity.snapshot()["relay_retained_bytes"] == 0
    if blocked_phase != "start":
        assert closed.is_set()
    assert not [t for t in asyncio.all_tasks() if t.get_name().startswith("relay-")]


async def test_passthrough_middleware_preserves_stream_headers_and_request_context(monkeypatch):
    import httpx
    from fastapi.responses import Response
    from app.config import get_settings
    from app.services.observability.request_context import current_request_id

    settings = get_settings()
    monkeypatch.setattr(settings, "debug", False)
    app = create_app()

    @app.get("/header-contract-test")
    async def endpoint():
        assert current_request_id() == "request-original"
        return Response("synthetic", media_type="text/event-stream", headers={
            "X-Request-Id": "upstream-preserved", "Cache-Control": "no-cache, no-transform"})

    before = current_request_id()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        response = await client.get("/header-contract-test", headers={"X-Request-Id": "request-original"})
    assert current_request_id() == before
    assert response.headers["X-Request-Id"] == "upstream-preserved"
    assert response.headers["Cache-Control"] == "no-cache, no-transform"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Strict-Transport-Security"] == "max-age=31536000; includeSubDomains"
