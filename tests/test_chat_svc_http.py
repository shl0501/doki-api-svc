"""ChatSvcRest 전송 계층 — URL 이스케이프·헤더·타임아웃·실패 처리."""

import httpx

from app.config import Settings
from app.services.character.chat_svc_http import ChatSvcRest


def _settings(**overrides) -> Settings:
    values = {
        "chat_svc_base_url": "http://chat-svc.test",
        "chat_svc_internal_token": "internal-token",
        "chat_svc_timeout_seconds": 3.0,
        "chat_svc_turn_timeout_seconds": 45.0,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _capturing_client(captured: list[httpx.Request]) -> httpx.AsyncClient:
    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"ok": True})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_get_quotes_path_segments_and_signs_headers():
    captured: list[httpx.Request] = []
    client = _capturing_client(captured)
    try:
        rest = ChatSvcRest(client, _settings())
        res = await rest.get(
            ChatSvcRest.run_path("run/1?x", "finalize"), member_id=42
        )
        assert res is not None and res.status_code == 200
        request = captured[0]
        assert str(request.url) == "http://chat-svc.test/v1/runs/run%2F1%3Fx/finalize"
        assert request.headers["X-User-Id"] == "42"
        assert request.headers["X-RQC-Internal-Token"] == "internal-token"
        # GET 은 본문이 없다 — Content-Type 도 없어야 한다(upstream 규약).
        assert "Content-Type" not in request.headers
    finally:
        await client.aclose()


async def test_generation_lookup_encodes_arbitrary_client_message_id_as_query():
    captured: list[httpx.Request] = []
    client = _capturing_client(captured)
    try:
        rest = ChatSvcRest(client, _settings())
        await rest.get(
            ChatSvcRest.generation_path("run/1", "../client/%2F.with/slash"),
            member_id=42,
        )
        request = captured[0]
        assert request.url.raw_path == (
            b"/v1/runs/run%2F1/generation?"
            b"clientMessageId=..%2Fclient%2F%252F.with%2Fslash"
        )
        assert request.url.params["clientMessageId"] == "../client/%2F.with/slash"
    finally:
        await client.aclose()


async def test_post_sends_json_content_type_and_extra_headers():
    captured: list[httpx.Request] = []
    client = _capturing_client(captured)
    try:
        rest = ChatSvcRest(client, _settings())
        res = await rest.post(
            ChatSvcRest.session_path("seo jian", "CH/1"),
            member_id=7,
            json={"voiceSet": None},
            extra_headers={"Idempotency-Key": "idem-1"},
        )
        assert res is not None
        request = captured[0]
        assert str(request.url) == (
            "http://chat-svc.test/v1/me/characters/seo%20jian/chapters/CH%2F1/session"
        )
        assert request.headers["Content-Type"] == "application/json"
        assert request.headers["Idempotency-Key"] == "idem-1"
    finally:
        await client.aclose()


async def test_timeout_defaults_to_lookup_and_overrides_per_request():
    captured: list[httpx.Request] = []
    client = _capturing_client(captured)
    try:
        rest = ChatSvcRest(client, _settings())
        await rest.get(ChatSvcRest.journey_path("seo-jian"), member_id=1)
        await rest.post(
            ChatSvcRest.run_path("run-1", "finalize"),
            member_id=1,
            json={},
            timeout=45.0,
        )
        lookup = captured[0].extensions["timeout"]
        turn = captured[1].extensions["timeout"]
        assert lookup["read"] == 3.0
        assert turn["read"] == 45.0
    finally:
        await client.aclose()


async def test_transport_error_returns_none():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        rest = ChatSvcRest(client, _settings())
        assert await rest.get(ChatSvcRest.run_path("run-1"), member_id=1) is None
    finally:
        await client.aclose()


async def test_unconfigured_base_short_circuits_without_client(monkeypatch):
    def forbid(*args, **kwargs):
        raise AssertionError("base 미설정이면 클라이언트를 만들면 안 된다")

    monkeypatch.setattr(httpx, "AsyncClient", forbid)
    rest = ChatSvcRest(None, _settings(chat_svc_base_url=""))
    assert rest.configured is False
    assert await rest.get(ChatSvcRest.journey_path("seo-jian"), member_id=1) is None
    assert (
        await rest.post(ChatSvcRest.run_path("run-1"), member_id=1, json={}) is None
    )


async def test_injected_client_is_not_owned():
    captured: list[httpx.Request] = []
    client = _capturing_client(captured)
    try:
        rest = ChatSvcRest(client, _settings())
        await rest.get(ChatSvcRest.journey_path("seo-jian"), member_id=1)
        assert client.is_closed is False
    finally:
        await client.aclose()


async def test_fallback_opens_single_use_client(monkeypatch):
    captured: list[httpx.Request] = []
    created: list[httpx.AsyncClient] = []
    real_client = httpx.AsyncClient

    def recording_client(*args, **kwargs):
        client = real_client(
            transport=httpx.MockTransport(
                lambda request: (captured.append(request), httpx.Response(200, json={}))[1]
            ),
            timeout=kwargs.get("timeout"),
        )
        created.append(client)
        return client

    monkeypatch.setattr(httpx, "AsyncClient", recording_client)
    rest = ChatSvcRest(None, _settings())
    res = await rest.get(ChatSvcRest.journey_path("seo-jian"), member_id=1)
    assert res is not None and res.status_code == 200
    assert len(created) == 1
    # 일회용은 요청이 끝나면 닫혀 있어야 한다 — 안 닫으면 테스트 컨텍스트에서 샌다.
    assert created[0].is_closed is True
