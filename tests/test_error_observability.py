"""오류 원인 기록과 동시 접속 지표(LLD-D 2·3·6장).

- 세 오류 경로(`_coded_error`·`_prestream_error_response`/`public_error_response`·공통
  `HTTPException` 처리기)가 `X-Error-Code` 를 붙이고, 요청 기록이 그 코드를 남긴다.
- `api.request` 를 최상위 JSON 필드로도 남긴다.
- 요청 밖 chat-svc 호출은 `job-<uuid>` 를 싣는다.
- 클립 선택 실패 로그에 공급자·모델·상태 코드·메시지가 실리고, 결과가 구간별로 모인다.
- EMF 지표 줄의 모양과 값.

전부 기본은 꺼져 있다 — 꺼진 채로는 예전과 같은지도 함께 본다.
"""

from __future__ import annotations

import json
import logging
import random
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import Settings, get_settings
from app.logging_config import OperationalFormatter
from app.middleware import request_logging
from app.middleware.request_logging import RequestLoggingMiddleware
from app.services.observability import events
from app.errors import DomainError
from app.services.observability.error_code import (
    ERROR_CODE_HEADER,
    coded_http_exception_handler,
    domain_error_handler,
)
from app.services.observability.request_context import (
    bind_request_id,
    is_valid_request_id,
    outbound_request_id,
    unbind_request_id,
)


@pytest.fixture
def flags(monkeypatch):
    settings = get_settings()

    def turn_on(**values):
        for name, value in values.items():
            monkeypatch.setattr(settings, name, value)

    return turn_on


@pytest.fixture
def recorded(monkeypatch):
    rows: list[dict] = []

    def record(kind, *, member_id=None, character_id=None, detail=None):
        rows.append({"kind": kind, "detail": detail or {}})

    monkeypatch.setattr(request_logging.events, "record", record)
    return rows


def _error_app() -> FastAPI:
    from app.services.chat_stream.errors import ChatStreamRejected
    from app.services.chat_stream.upstream import (
        ChatStreamUnavailable,
        NormalizedUpstreamError,
        public_error_response,
    )

    app = FastAPI()
    app.add_middleware(RequestLoggingMiddleware)
    app.add_exception_handler(StarletteHTTPException, coded_http_exception_handler)
    app.add_exception_handler(DomainError, domain_error_handler)

    @app.get("/coded")
    async def coded():
        raise ChatStreamRejected(
            503, "CHAT_STREAM_CAPACITY_EXCEEDED", retryable=True, headers={"Retry-After": "1"}
        )

    @app.get("/plain")
    async def plain():
        raise HTTPException(status_code=409, detail={"code": "VOICE_TURN_NOT_READY"})

    @app.get("/prose")
    async def prose():
        raise HTTPException(status_code=404, detail="Not Found")

    @app.get("/lowercase")
    async def lowercase():
        raise HTTPException(status_code=400, detail={"code": "free text\r\nX-Evil: 1"})

    @app.get("/prestream")
    async def prestream():
        # 응답 전 스트림 실패: 라우트가 턴 id 를 실어 그대로 올린다.
        exc = ChatStreamUnavailable("chat-svc stream unavailable")
        exc.headers["X-Chat-Turn-Id"] = "turn-1"
        raise exc

    @app.get("/upstream")
    async def upstream():
        return public_error_response(
            NormalizedUpstreamError(429, "GENERATION_CAPACITY_EXCEEDED", True, "3")
        )

    return app


async def _get(app: FastAPI, path: str) -> httpx.Response:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        return await client.get(path)


# ── 2.1 X-Error-Code ─────────────────────────────────────────────


@pytest.mark.parametrize(
    "path, status, code",
    [
        ("/coded", 503, "CHAT_STREAM_CAPACITY_EXCEEDED"),
        ("/plain", 409, "VOICE_TURN_NOT_READY"),
        ("/prestream", 502, "CHAT_STREAM_UNAVAILABLE"),
        ("/upstream", 429, "GENERATION_CAPACITY_EXCEEDED"),
    ],
)
async def test_error_paths_carry_code_header_and_request_record(
    flags, recorded, caplog, path, status, code
):
    flags(error_code_header_enabled=True)
    with caplog.at_level(logging.INFO, logger="dokilabs.request"):
        res = await _get(_error_app(), path)

    assert res.status_code == status
    # 헤더는 하나만 — _coded_error 와 공통 처리기가 겹쳐 두 번 붙지 않는다.
    assert res.headers.get_list(ERROR_CODE_HEADER) == [code]
    assert res.json()["detail"]["code"] == code
    [row] = [r for r in recorded if r["kind"] == "api.request"]
    assert row["detail"]["code"] == code
    line = [r for r in caplog.records if r.name == "dokilabs.request"][-1]
    assert f"code={code}" in line.getMessage()


async def test_coded_error_keeps_existing_headers(flags):
    flags(error_code_header_enabled=True)
    res = await _get(_error_app(), "/coded")
    assert res.headers["Retry-After"] == "1"
    assert res.json()["detail"] == {"code": "CHAT_STREAM_CAPACITY_EXCEEDED", "retryable": True}


async def test_prestream_keeps_turn_header(flags):
    flags(error_code_header_enabled=True)
    res = await _get(_error_app(), "/prestream")
    assert res.headers["X-Chat-Turn-Id"] == "turn-1"


@pytest.mark.parametrize("path", ["/prose", "/lowercase"])
async def test_non_code_details_get_no_header(flags, recorded, path):
    flags(error_code_header_enabled=True)
    res = await _get(_error_app(), path)
    assert ERROR_CODE_HEADER not in res.headers
    assert "code" not in recorded[-1]["detail"]


async def test_header_is_off_by_default(recorded, caplog):
    assert get_settings().error_code_header_enabled is False
    with caplog.at_level(logging.INFO, logger="dokilabs.request"):
        for path in ("/coded", "/plain", "/prestream", "/upstream"):
            res = await _get(_error_app(), path)
            assert ERROR_CODE_HEADER not in res.headers
    assert all("code" not in r["detail"] for r in recorded)
    assert all("code=" not in r.getMessage() for r in caplog.records if r.name == "dokilabs.request")


def test_both_apps_install_the_coded_handler():
    from app.main import app as api_app
    from app.web_main import create_web_app

    for app in (api_app, create_web_app()):
        assert app.exception_handlers[StarletteHTTPException] is coded_http_exception_handler


async def test_real_app_route_carries_code(flags, client, db):
    """실제 앱의 라우트가 던진 HTTPException 도 공통 처리기를 지나 헤더를 얻는다."""
    from app.models.member.member import Member
    from app.services.auth import create_access_token

    flags(error_code_header_enabled=True)
    db.add(Member(id=1, status="guest"))
    await db.commit()
    res = await client.post(
        "/api/v1/members/me/attendance",
        headers={"Authorization": f"Bearer {create_access_token(1)}"},
    )
    assert res.status_code == 403
    assert res.json()["detail"] == {"code": "GUEST_NOT_ALLOWED"}
    assert res.headers[ERROR_CODE_HEADER] == "GUEST_NOT_ALLOWED"


# ── 2.1 최상위 JSON 필드 ─────────────────────────────────────────


def _render(name: str, message: str, extra: dict) -> dict:
    record = logging.LogRecord(name, logging.INFO, __file__, 1, message, (), None)
    for key, value in extra.items():
        setattr(record, key, value)
    return json.loads(OperationalFormatter().format(record))


def test_api_request_event_line_has_top_level_fields(flags):
    flags(structured_request_log_enabled=True)
    event = {
        "at": "2026-11-02T00:00:00+00:00", "kind": "api.request", "member_id": None,
        "character_id": None,
        "detail": {"method": "POST", "path": "/api/v1/conversations/{ref}/messages:stream",
                   "status": 502, "ms": 12.5, "request_id": "req-1",
                   "code": "CHAT_STREAM_UNAVAILABLE"},
    }
    line = _render("dokilabs.event", json.dumps(event), events._stdout_fields(event))
    assert line["event"] == "api.request"
    assert line["httpMethod"] == "POST"
    assert line["route"] == "/api/v1/conversations/{ref}/messages:stream"
    assert line["statusCode"] == 502
    assert line["durationMs"] == 12.5
    assert line["requestId"] == "req-1"
    assert line["errorCode"] == "CHAT_STREAM_UNAVAILABLE"
    # 기존 질의가 읽는 메시지 문자열은 그대로다.
    assert json.loads(line["message"]) == event


def test_structured_fields_only_for_api_request_and_only_when_enabled(flags):
    event = {"kind": "api.request", "detail": {"status": 500}}
    assert events._stdout_fields(event) == {}
    flags(structured_request_log_enabled=True)
    assert events._stdout_fields({"kind": "clip.pick", "detail": {"clip_key": "x"}}) == {}


async def test_completion_line_has_top_level_fields(flags, recorded, caplog):
    flags(error_code_header_enabled=True, structured_request_log_enabled=True)
    with caplog.at_level(logging.INFO, logger="dokilabs.request"):
        await _get(_error_app(), "/prestream")
    record = [r for r in caplog.records if r.name == "dokilabs.request"][-1]
    rendered = json.loads(OperationalFormatter().format(record))
    assert rendered["route"] == "/prestream"
    assert rendered["httpMethod"] == "GET"
    assert rendered["statusCode"] == 502
    assert rendered["errorCode"] == "CHAT_STREAM_UNAVAILABLE"
    assert is_valid_request_id(rendered["requestId"])


# ── 2.3 요청 ID 전달 ─────────────────────────────────────────────


def test_outbound_request_id_prefers_request_context():
    token = bind_request_id("req-ctx-1")
    try:
        assert outbound_request_id(job_fallback=True) == "req-ctx-1"
    finally:
        unbind_request_id(token)


def test_outbound_request_id_without_context():
    assert outbound_request_id() is None
    first = outbound_request_id(job_fallback=True)
    second = outbound_request_id(job_fallback=True)
    assert first.startswith("job-") and is_valid_request_id(first)
    assert first != second


def _settings(**values) -> Settings:
    return Settings(
        _env_file=None, chat_svc_base_url="http://chat-svc.test",
        chat_svc_internal_token="internal-token", **values,
    )


async def _rest_headers(settings: Settings) -> dict:
    from app.services.character.chat_svc_http import ChatSvcRest

    captured: dict = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured.update(request.headers)
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await ChatSvcRest(http, settings).get("/v1/runs/run_1", member_id=42)
    return captured


async def test_chat_svc_rest_sends_job_id_outside_requests():
    headers = await _rest_headers(_settings(chat_svc_job_request_id_enabled=True))
    assert headers["x-request-id"].startswith("job-")
    assert "x-request-id" not in await _rest_headers(_settings())


def test_chat_stream_upstream_sends_job_id_outside_requests():
    from app.services.chat_stream.upstream import ChatSvcUpstream

    upstream = ChatSvcUpstream(None, _settings(chat_svc_job_request_id_enabled=True))
    assert upstream._request_headers(1, include_content_type=False)["X-Request-Id"].startswith("job-")
    upstream = ChatSvcUpstream(None, _settings())
    assert "X-Request-Id" not in upstream._request_headers(1, include_content_type=False)


@pytest.mark.parametrize("enabled", [True, False])
async def test_lifecycle_commands_carry_request_id(monkeypatch, enabled):
    from app.services.character import chat_svc
    from app.services.character import chat_svc_lifecycle as transport
    from app.services.character.chat_svc_http import ChatSvcRest
    from app.services.common.capacity import CapacityBudgets, install_budgets

    install_budgets(CapacityBudgets())
    captured: dict = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured.update(request.headers)
        return httpx.Response(200, json={"ok": True})

    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            rest = ChatSvcRest(http, _settings(chat_svc_job_request_id_enabled=enabled))
            monkeypatch.setattr(chat_svc, "_rest", lambda: rest)
            token = bind_request_id("req-life-1")
            try:
                await transport._request("/v1/runs/run_1/end", {}, member_id=7)
            finally:
                unbind_request_id(token)
            in_request = captured.pop("x-request-id", None)
            await transport._request("/v1/runs/run_1/end", {}, member_id=7)
            outside = captured.get("x-request-id")
    finally:
        install_budgets(None)

    if enabled:
        assert in_request == "req-life-1"
        assert outside.startswith("job-")
    else:
        assert in_request is None and outside is None


# ── 3장 클립 선택 실패 ───────────────────────────────────────────


class _BrokenChoiceClient:
    """systemone 처럼 생겼지만 늘 400 을 돌려받는 클라이언트."""

    model = "jev-old"
    provider = "opencode"

    async def complete(self, _request):
        from app.services.character_chat.llm.client import OpenAICompatibleLLMError

        raise OpenAICompatibleLLMError(
            "opencode clip pick API request failed: HTTP 400",
            status_code=400,
            detail='{"error": {"message": "model jev-old is not available\n' + "x" * 400 + '"}}',
        )


def _clip_settings(**values):
    return SimpleNamespace(
        clip_pick_judgment=False, clip_pick_timeout_seconds=0.1, **values
    )


_CANDIDATES = [{"clip_key": "smile_good"}, {"clip_key": "angry_good"}]
_CONTEXT = "유저: 닥쳐\n캐릭터가 방금 한 말: 거슬리네요."


async def test_clip_pick_failure_logs_provider_model_status_and_message(monkeypatch, caplog):
    from app.services.character import clip_picker

    monkeypatch.setattr(clip_picker, "_client", lambda: _BrokenChoiceClient())
    monkeypatch.setattr(
        clip_picker, "get_settings",
        lambda: _clip_settings(clip_pick_failure_detail_enabled=True,
                               clip_pick_outcome_interval_seconds=300.0),
    )
    monkeypatch.setattr(clip_picker, "_outcomes", clip_picker._OutcomeWindow())
    with caplog.at_level(logging.WARNING, logger=clip_picker.logger.name):
        await clip_picker.pick_clip(
            _CANDIDATES, role="followup", context=_CONTEXT, rng=random.Random(1), allow_none=True
        )

    [record] = [r for r in caplog.records if r.getMessage().startswith("clip_pick.failed")]
    message = record.getMessage()
    assert "error=OpenAICompatibleLLMError" in message
    assert "provider=opencode" in message
    assert "model=jev-old" in message
    assert "status=400" in message
    detail = message.split("detail=", 1)[1]
    assert "model jev-old is not available" in detail
    assert len(detail) == 200 and "\n" not in detail
    assert clip_picker._outcomes._counts == {"followup": [1, 1, 1]}


async def test_clip_pick_failure_log_is_unchanged_when_off(monkeypatch, caplog):
    from app.services.character import clip_picker

    monkeypatch.setattr(clip_picker, "_client", lambda: _BrokenChoiceClient())
    monkeypatch.setattr(clip_picker, "get_settings", lambda: _clip_settings())
    monkeypatch.setattr(clip_picker, "_outcomes", clip_picker._OutcomeWindow())
    with caplog.at_level(logging.WARNING, logger=clip_picker.logger.name):
        await clip_picker.pick_clip(
            _CANDIDATES, role="followup", context=_CONTEXT, rng=random.Random(1), allow_none=True
        )
    messages = [r.getMessage() for r in caplog.records if r.getMessage().startswith("clip_pick.failed")]
    assert messages == ["clip_pick.failed role=followup error=OpenAICompatibleLLMError"]
    assert clip_picker._outcomes._counts == {}


def test_sdk_error_status_is_read_from_cause():
    from app.services.character import clip_picker
    from app.services.character_chat.llm.client import OpenAICompatibleLLMError

    class _SdkError(Exception):
        status_code = 429

    try:
        try:
            raise _SdkError("Error code: 429 - quota")
        except _SdkError as cause:
            raise OpenAICompatibleLLMError("gemini clip pick API request failed: _SdkError") from cause
    except OpenAICompatibleLLMError as exc:
        assert clip_picker._status_code(exc) == 429
        assert "quota" in clip_picker._safe_message(exc, 200)
    assert clip_picker._safe_message(TimeoutError(), 200) == "-"


async def test_systemone_error_carries_status_and_body():
    from app.services.character_chat.llm.client import (
        OpenAICompatibleLLMError,
        SystemOneChoiceClient,
    )

    client = SystemOneChoiceClient(
        api_key="oc", model="jev-1", base_url="http://oc.test", timeout_seconds=1,
        provider="opencode",
    )
    await client._http.aclose()
    client._http = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(400, text='{"error":"ModelProtocolUnsupported"}')
        )
    )
    with pytest.raises(OpenAICompatibleLLMError) as caught:
        await client.choose(state="s", instructions="i", criteria={"a": "b"})
    await client._http.aclose()
    assert caught.value.provider_status_code == 400
    assert "ModelProtocolUnsupported" in caught.value.provider_detail
    assert client.provider == "opencode"


def test_outcome_window_flushes_per_interval(caplog):
    from app.services.character import clip_picker

    window = clip_picker._OutcomeWindow()
    with caplog.at_level(logging.INFO, logger=clip_picker.logger.name):
        window.note("reaction", failed=False, fallback=False, interval=300, now=0)
        window.note("reaction", failed=True, fallback=True, interval=300, now=10)
        window.note("followup", failed=True, fallback=False, interval=300, now=20)
        assert not [r for r in caplog.records if "clip_pick.outcome" in r.getMessage()]
        window.note("reaction", failed=False, fallback=False, interval=300, now=301)

    lines = [r.getMessage() for r in caplog.records if "clip_pick.outcome" in r.getMessage()]
    assert lines == [
        "clip_pick.outcome role=followup total=1 failed=1 fallback=0",
        "clip_pick.outcome role=reaction total=2 failed=1 fallback=1",
    ]
    assert window._counts == {"reaction": [1, 0, 0]}


# ── 6장 EMF 지표 ─────────────────────────────────────────────────


def test_emf_line_shape():
    from app.services.observability.gauges import emf_line, namespace

    line = json.loads(emf_line(namespace("dev"), {"OpenChatStreams": 3, "ActiveCalls": 2},
                               timestamp_ms=1_700_000_000_000))
    directive = line["_aws"]["CloudWatchMetrics"][0]
    assert line["_aws"]["Timestamp"] == 1_700_000_000_000
    assert directive["Namespace"] == "Influencer/dev/api"
    assert directive["Dimensions"] == [[]]
    assert {m["Name"] for m in directive["Metrics"]} == {"OpenChatStreams", "ActiveCalls"}
    assert line["OpenChatStreams"] == 3 and line["ActiveCalls"] == 2


async def test_gauges_collect_streams_calls_and_members(db_session_factory):
    from app.models.chatting.video_chatting import VideoChatting
    from app.models.observability.event_log import EventLog
    from app.services.observability.gauges import GaugeEmitter

    now = datetime.now(timezone.utc)
    async with db_session_factory() as db:
        db.add_all([
            VideoChatting(member_id=1, character_id=7, member_character_id=1, status="active"),
            VideoChatting(member_id=2, character_id=7, member_character_id=2, status="active"),
            VideoChatting(member_id=3, character_id=7, member_character_id=3, status="ended"),
            EventLog(kind="call.start", member_id=1, at=now - timedelta(minutes=1), detail={}),
            EventLog(kind="clip.pick", member_id=1, at=now - timedelta(minutes=2), detail={}),
            EventLog(kind="call.leave", member_id=2, at=now - timedelta(minutes=4), detail={}),
            EventLog(kind="call.start", member_id=3, at=now - timedelta(minutes=9), detail={}),
            EventLog(kind="api.request", member_id=None, at=now, detail={}),
        ])
        await db.commit()

    emitter = GaugeEmitter(
        app_state=SimpleNamespace(chat_stream_capacity=SimpleNamespace(active_streams=4)),
        session_factory=db_session_factory, app_env="dev", interval_seconds=60,
        stream_gauges=True, db_gauges=True, include_members=True,
    )
    assert await emitter.collect(now=now) == {
        "OpenChatStreams": 4, "ActiveCalls": 2, "ActiveMembers5m": 2,
    }

    http_only = GaugeEmitter(
        app_state=SimpleNamespace(chat_stream_capacity=SimpleNamespace(active_streams=1)),
        session_factory=db_session_factory, app_env="dev", interval_seconds=60,
        stream_gauges=True, db_gauges=False, include_members=True,
    )
    assert await http_only.collect(now=now) == {"OpenChatStreams": 1}


async def test_gauge_line_is_raw_json_on_stdout(db_session_factory, capsys):
    from app.services.observability import gauges

    emitter = gauges.GaugeEmitter(
        app_state=SimpleNamespace(chat_stream_capacity=SimpleNamespace(active_streams=5)),
        session_factory=db_session_factory, app_env="prod", interval_seconds=60,
        stream_gauges=True, db_gauges=False, include_members=False,
    )
    gauges._install_raw_handler()
    await emitter.emit_once()
    last = capsys.readouterr().out.strip().splitlines()[-1]
    line = json.loads(last)
    assert line["OpenChatStreams"] == 5
    assert line["_aws"]["CloudWatchMetrics"][0]["Namespace"] == "Influencer/prod/api"

