"""ChatSvcRest 전송 계층 — URL 이스케이프·헤더·타임아웃·실패 처리."""

import httpx

from app.config import Settings
from app.services.character.chat_svc_http import ChatSvcRest
from tests.chat_clients import make_chat


def _settings(**overrides) -> Settings:
    values = {
        "chat_svc_base_url": "http://chat-svc.test",
        "chat_svc_internal_token": "internal-token",
        "chat_svc_timeout_seconds": 3.0,
        "chat_svc_turn_timeout_seconds": 45.0,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _capture(captured: list[httpx.Request]):
    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"ok": True})

    return handler


def _capturing_client(captured: list[httpx.Request]) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(_capture(captured)))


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
            json={"voiceId": None},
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


async def test_timeout_is_the_clients_and_a_budget_only_shortens_it():
    """시한은 진입점이 클라이언트를 만들 때 싣는다(ADR-0035 X3). 호출 자리는 남은 예산만 넘긴다."""
    captured: list[httpx.Request] = []
    chat = make_chat(_capture(captured), settings=_settings())
    await chat.lookup.get(ChatSvcRest.journey_path("seo-jian"), member_id=1)
    await chat.turn.post(ChatSvcRest.run_path("run-1", "finalize"), member_id=1, json={})
    await chat.lookup.get(ChatSvcRest.run_path("run-1"), member_id=1, timeout=1.5)
    lookup, turn, budget = (request.extensions["timeout"] for request in captured)
    assert lookup["read"] == 3.0
    assert turn["read"] == 45.0
    assert budget["read"] == 1.5


async def test_transport_error_returns_none():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        rest = ChatSvcRest(client, _settings())
        assert await rest.get(ChatSvcRest.run_path("run-1"), member_id=1) is None
    finally:
        await client.aclose()


async def test_unconfigured_base_short_circuits_without_request():
    def forbid(request: httpx.Request) -> httpx.Response:
        raise AssertionError("base 미설정이면 요청을 보내면 안 된다")

    client = httpx.AsyncClient(transport=httpx.MockTransport(forbid))
    rest = ChatSvcRest(client, _settings(chat_svc_base_url=""))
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
