"""요청 상관관계 ID — 수신·생성·로깅·응답 반환.

전파 계약의 정본은 chat-svc 의 토큰 규칙이다: 여기서 무효로 버린 값을
그대로 보냈다면 chat-svc 가 400 으로 거절했을 값이어야 한다.
"""

from __future__ import annotations

import logging

from app.services.observability.request_context import (
    is_valid_request_id,
    resolve_request_id,
)


# ── resolve_request_id 단위 ──────────────────────────────────────


def test_valid_inbound_request_id_is_kept():
    assert resolve_request_id({"X-Request-Id": "req-abc.1:2"}) == "req-abc.1:2"


def test_invalid_inbound_request_id_is_silently_replaced():
    # `=` 는 chat-svc 토큰 규칙 위반 — 전파하면 400 이 났을 값이다.
    resolved = resolve_request_id({"X-Request-Id": "Root=1-abc"})
    assert resolved != "Root=1-abc"
    assert is_valid_request_id(resolved)


def test_alb_trace_root_is_extracted():
    trace = "Root=1-67891233-abcdef012345678912345678;Parent=53995c3f42cd8ad8;Sampled=1"
    assert (
        resolve_request_id({"X-Amzn-Trace-Id": trace})
        == "1-67891233-abcdef012345678912345678"
    )


def test_generated_id_passes_token_rule():
    assert is_valid_request_id(resolve_request_id({}))


def test_amzn_trace_raw_value_never_passes_token_rule():
    # 원문을 그대로 전파하는 회귀를 막는 고정핀.
    assert not is_valid_request_id("Root=1-67891233-abcdef012345678912345678")


# ── 미들웨어 통합 ────────────────────────────────────────────────


async def test_response_echoes_valid_request_id(client):
    res = await client.get("/health", headers={"X-Request-Id": "req-echo-1"})
    assert res.headers["X-Request-Id"] == "req-echo-1"


async def test_response_replaces_invalid_request_id(client):
    res = await client.get("/health", headers={"X-Request-Id": "bad=value"})
    returned = res.headers["X-Request-Id"]
    assert returned != "bad=value"
    assert is_valid_request_id(returned)


async def test_completion_line_logs_template_not_raw_path(client, caplog):
    with caplog.at_level(logging.INFO, logger="dokilabs.request"):
        await client.get(
            "/nonexistent/member-secret-42", headers={"X-Request-Id": "req-log-1"}
        )

    lines = [r for r in caplog.records if r.name == "dokilabs.request"]
    assert lines, "완료 라인이 남아야 한다"
    record = lines[-1]
    # 매칭 안 된 경로는 raw path 대신 <unmatched> — 미지의 경로에 실려 온
    # 토큰·실값이 로그에 남지 않는다.
    assert "<unmatched>" in record.getMessage()
    assert "member-secret-42" not in record.getMessage()
    assert record.request_id == "req-log-1"


async def test_completion_line_logs_route_template(client, caplog):
    with caplog.at_level(logging.INFO, logger="dokilabs.request"):
        await client.get("/health")

    record = [r for r in caplog.records if r.name == "dokilabs.request"][-1]
    assert "/health" in record.getMessage()
    assert is_valid_request_id(record.request_id)


# ── outbound 전파 ────────────────────────────────────────────────


async def test_chat_svc_rest_propagates_bound_request_id():
    import httpx

    from app.config import Settings
    from app.services.character.chat_svc_http import ChatSvcRest
    from app.services.observability.request_context import (
        bind_request_id,
        unbind_request_id,
    )

    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["headers"] = dict(request.headers)
        return httpx.Response(200, json={})

    settings = Settings(
        _env_file=None,
        chat_svc_base_url="http://chat-svc.test",
        chat_svc_internal_token="internal-token",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        rest = ChatSvcRest(http, settings)

        token = bind_request_id("req-outbound-1")
        try:
            await rest.get("/v1/runs/run_1", member_id=42)
        finally:
            unbind_request_id(token)
        assert captured["headers"]["x-request-id"] == "req-outbound-1"

        # 요청 컨텍스트 밖(기동 복구 등)에서는 헤더를 싣지 않는다 —
        # chat-svc 가 자기 ID 를 만든다.
        await rest.get("/v1/runs/run_1", member_id=42)
        assert "x-request-id" not in captured["headers"]
