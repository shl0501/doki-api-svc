"""Chat's HTTP error envelopes must survive the API's safe public boundary."""

import json

import httpx
import pytest
from sqlalchemy import select

from app.api.routes import conversation_stream
from app.config import Settings
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.types import StreamTurnStatus
from app.services.chat_stream.upstream import (
    ChatSvcUpstream,
    ManagedUpstream,
    normalize_upstream_error,
    public_error_response,
)
from tests.test_conversation_stream_api import (
    BytesStream,
    _accepted,
    _finite_generation,
    _output_ready,
    _request,
    _seed_member_and_character,
    _stream_app,
)
from tests.test_conversation_stream_api import (
    maker as maker,  # noqa: PLC0414 -- pytest fixture registration
)

ERROR_CASES = [
    (429, "GENERATION_CAPACITY_EXCEEDED", True),
    (503, "ASSESSMENT_CAPACITY_EXCEEDED", True),
    (409, "GENERATION_IN_PROGRESS", True),
    (409, "OPENING_WINDOW_CLOSED", False),
]


def _chat_envelope(code, retryable, operation):
    # Matches Chat http_errors._static and _run_extras, including private prose.
    error = {"code": code, "retryable": retryable, "message": "private upstream detail"}
    if code in {"GENERATION_IN_PROGRESS", "OPENING_WINDOW_CLOSED"}:
        error["runId"] = "run-1"
        if operation == "messages":
            error["turnUnchanged"] = True
    return {"detail": {"error": error}}


@pytest.mark.parametrize("status,code,retryable", ERROR_CASES)
@pytest.mark.parametrize("operation", ["messages", "opening"])
async def test_real_chat_error_envelopes_preserve_only_public_contract(
    status, code, retryable, operation
):
    stream = BytesStream(
        [json.dumps(_chat_envelope(code, retryable, operation)).encode()]
    )
    upstream = ManagedUpstream(
        httpx.Response(status, headers={"Retry-After": "2"}, stream=stream)
    )
    public = public_error_response(
        await normalize_upstream_error(upstream), turn_id="turn-1"
    )

    assert public.status_code == status
    assert json.loads(public.body) == {"detail": {"code": code, "retryable": retryable}}
    assert public.headers["x-chat-turn-id"] == "turn-1"
    assert public.headers.get("retry-after") == ("2" if retryable else None)
    assert stream.closed


@pytest.mark.parametrize(
    "status,code",
    [
        (429, "GENERATION_CAPACITY_EXCEEDED"),
        (503, "ASSESSMENT_CAPACITY_EXCEEDED"),
    ],
)
@pytest.mark.parametrize(
    "retry_after,want_429,want_503",
    [
        ("3", "3", "3"),
        ("0", "1", "1"),
        ("invalid", "1", "1"),
        (None, "1", "1"),
        ("Wed, 21 Oct 2037 07:28:00 GMT", "Wed, 21 Oct 2037 07:28:00 GMT", "1"),
    ],
)
async def test_capacity_has_safe_retry_delay_with_real_message(
    status, code, retry_after, want_429, want_503
):
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    upstream = ManagedUpstream(
        httpx.Response(
            status, headers=headers, json=_chat_envelope(code, True, "messages")
        )
    )
    public = public_error_response(await normalize_upstream_error(upstream))
    assert public.status_code == status
    assert public.headers["retry-after"] == (want_429 if status == 429 else want_503)


@pytest.mark.parametrize(
    "field,value",
    [
        ("message", None),
        ("message", 7),
        ("message", True),
        ("message", []),
        ("message", {}),
        ("runId", ""),
        ("runId", None),
        ("runId", 7),
        ("turnUnchanged", "true"),
        ("turnUnchanged", 1),
        ("turnUnchanged", None),
    ],
)
async def test_malformed_documented_optional_fields_are_not_trusted(field, value):
    envelope = _chat_envelope("GENERATION_IN_PROGRESS", True, "messages")
    envelope["detail"]["error"][field] = value
    public = public_error_response(
        await normalize_upstream_error(
            ManagedUpstream(httpx.Response(409, json=envelope))
        )
    )
    assert public.status_code == 502
    assert json.loads(public.body) == {
        "detail": {"code": "CHAT_STREAM_UNAVAILABLE", "retryable": True}
    }


@pytest.mark.parametrize("level", ["top", "detail", "error"])
async def test_unknown_error_envelope_extras_are_rejected(level):
    envelope = _chat_envelope("GENERATION_IN_PROGRESS", True, "messages")
    target = {
        "top": envelope,
        "detail": envelope["detail"],
        "error": envelope["detail"]["error"],
    }[level]
    target["privateExtra"] = "must-not-leak"
    public = public_error_response(
        await normalize_upstream_error(
            ManagedUpstream(httpx.Response(409, json=envelope))
        )
    )
    assert public.status_code == 502
    assert b"must-not-leak" not in public.body


@pytest.mark.parametrize("field,value", [("runId", "run-1"), ("turnUnchanged", True)])
async def test_run_extras_are_rejected_for_codes_without_that_producer_contract(
    field, value
):
    envelope = _chat_envelope("GENERATION_CAPACITY_EXCEEDED", True, "messages")
    envelope["detail"]["error"][field] = value
    error = await normalize_upstream_error(
        ManagedUpstream(httpx.Response(429, json=envelope))
    )
    assert error.status_code == 502


@pytest.mark.parametrize(
    "status,code,retryable",
    [
        (503, "GENERATION_CAPACITY_EXCEEDED", True),
        (429, "UNKNOWN_ERROR", True),
        (429, "GENERATION_CAPACITY_EXCEEDED", False),
        (409, "OPENING_WINDOW_CLOSED", True),
        (429, "GENERATION_CAPACITY_EXCEEDED", 1),
    ],
)
async def test_optional_message_does_not_widen_status_code_retryable_allowlist(
    status, code, retryable
):
    error = await normalize_upstream_error(
        ManagedUpstream(
            httpx.Response(
                status,
                json={
                    "detail": {
                        "error": {
                            "code": code,
                            "retryable": retryable,
                            "message": "private",
                        }
                    }
                },
            )
        )
    )
    assert error.status_code == 502


@pytest.mark.parametrize("length,want_status", [(0, 429), (16000, 429), (17000, 502)])
async def test_optional_message_still_obeys_bounded_error_body(length, want_status):
    envelope = _chat_envelope("GENERATION_CAPACITY_EXCEEDED", True, "messages")
    envelope["detail"]["error"]["message"] = "x" * length
    body = json.dumps(envelope).encode()
    stream = BytesStream([body[:8000], body[8000:]])
    error = await normalize_upstream_error(
        ManagedUpstream(httpx.Response(429, stream=stream))
    )
    assert error.status_code == want_status
    assert stream.closed


@pytest.mark.parametrize("status,code,retryable", ERROR_CASES)
@pytest.mark.parametrize("operation", ["messages", "opening"])
async def test_route_error_keeps_identity_and_retry_uses_same_pending_api_turn(
    monkeypatch, maker, status, code, retryable, operation
):
    await _seed_member_and_character(maker)
    calls = []
    streams = []
    capacity = StreamCapacity(limit=1)

    async def ensure_run(*args):
        return "run-1"

    # Rejected admission has no source job; fixed target 1 is safe to retry.
    async def generation_result(chat, member_id, run_id, client_message_id):
        if len(calls) < 2:
            return 404, {}
        result = _finite_generation(run_id=run_id, client_message_id=client_message_id,
            ready=True, turn_no=0 if operation == "opening" else 1,
            user_message=None if operation == "opening" else "hello")
        if operation == "opening":
            result["terminal"]["data"]["source"] = "generated"
        return 200, result

    monkeypatch.setattr(
        conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run
    )
    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run", ensure_run)
    monkeypatch.setattr(
        conversation_stream.chat_svc, "generation_result", generation_result
    )

    async def handler(request):
        calls.append(request)
        if len(calls) == 1:
            chunks = [json.dumps(_chat_envelope(code, retryable, operation)).encode()]
            response_status = status
            headers = {
                "Retry-After": "2",
                "X-RQC-Internal-Token": "must-not-leak",
                "X-Request-Id": "private-request",
            }
        else:
            chunks = [_accepted(), _output_ready()]
            if operation == "opening":
                chunks = [
                    chunk.replace(b'"turnNo":1', b'"turnNo":0') for chunk in chunks
                ]
                chunks[1] = chunks[1].replace(
                    b'"segments":', b'"source":"generated","segments":'
                )
            response_status = 200
            headers = {"Content-Type": "text/event-stream"}
        stream = BytesStream(chunks)
        streams.append(stream)
        return httpx.Response(response_status, headers=headers, stream=stream)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        upstream = ChatSvcUpstream(
            client,
            Settings(
                _env_file=None,
                chat_svc_base_url="http://chat-svc.test",
                chat_svc_internal_token="trusted-token",
            ),
        )
        app, get_settings = _stream_app(
            monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
        )
        body = (
            {"message": "hello", "client_message_id": "client-retry"}
            if operation == "messages"
            else {}
        )
        url = f"/api/v1/conversations/luna/{operation}:stream"
        try:
            first = await _request(
                app, "POST", url, json=body, headers={"X-Request-Id": "caller-request"}
            )
            assert first.status_code == status
            assert first.json() == {"detail": {"code": code, "retryable": retryable}}
            assert first.headers.get("retry-after") == ("2" if retryable else None)
            assert first.headers["x-request-id"] == "caller-request"
            assert "x-rqc-internal-token" not in first.headers
            turn_id = first.headers["x-chat-turn-id"]
            async with maker() as db:
                turns = list(await db.scalars(select(ChatStreamTurn)))
                assert len(turns) == 1
                turn = turns[0]
                assert (turn.id, turn.status, turn.chat_svc_run_id) == (
                    turn_id,
                    StreamTurnStatus.PENDING,
                    "run-1",
                )
                assert (
                    turn.generation_job_id,
                    turn.generation_attempt,
                    turn.terminal_event_id,
                ) == (None, 0, None)
                assert (
                    turn.failure_code,
                    turn.failure_retryable,
                    turn.last_event_id,
                ) == (None, None, 0)
                assert list(await db.scalars(select(ChattingHistory))) == []
                client_message_id = turn.client_message_id
            assert capacity.active == 0
            if retryable:
                second = await _request(app, "POST", url, json=body)
                assert second.status_code == 200
                assert second.headers["x-chat-turn-id"] == turn_id
                assert b"event: output_ready" in second.content
                async with maker() as db:
                    assert [
                        turn.id for turn in await db.scalars(select(ChatStreamTurn))
                    ] == [turn_id]
        finally:
            get_settings.cache_clear()

    assert capacity.active == 0
    assert all(stream.closed for stream in streams)
    for request in calls:
        assert request.url.path == f"/v1/runs/run-1/{operation}:stream"
        assert json.loads(request.content)["clientMessageId"] == client_message_id
        assert request.headers["x-user-id"] == "42"
        assert request.headers["x-rqc-internal-token"] == "trusted-token"


@pytest.mark.parametrize("operation", ["messages", "opening"])
async def test_real_opening_window_rejection_restores_only_confirmed_retry_failure(
    monkeypatch, maker, operation
):
    await _seed_member_and_character(maker)

    async def ensure_run(*args):
        return "run-1"

    monkeypatch.setattr(
        conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run
    )
    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run", ensure_run)
    calls = 0

    async def generation_result(chat, member_id, run_id, client_message_id):
        return 200, _finite_generation(
            run_id=run_id, client_message_id=client_message_id,
            user_message=None if operation == "opening" else "hello",
            turn_no=0 if operation == "opening" else 1,
        )

    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", generation_result)

    async def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(
            409, json=_chat_envelope("OPENING_WINDOW_CLOSED", False, operation)
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        upstream = ChatSvcUpstream(
            client, Settings(_env_file=None, chat_svc_base_url="http://chat-svc.test")
        )
        app, get_settings = _stream_app(
            monkeypatch,
            upstream=upstream,
            capacity=StreamCapacity(limit=1),
            session_factory=maker,
        )
        body = (
            {"message": "hello", "client_message_id": "client-retry"}
            if operation == "messages"
            else {}
        )
        url = f"/api/v1/conversations/luna/{operation}:stream"
        try:
            first = await _request(app, "POST", url, json=body)
            turn_id = first.headers["x-chat-turn-id"]
            async with maker() as db:
                turn = await db.get(ChatStreamTurn, turn_id)
                turn.status = StreamTurnStatus.FAILED
                turn.generation_job_id = "job-1"
                turn.generation_attempt = 1
                turn.execution_mode = "inline"
                turn.last_event_id = 2
                turn.terminal_event_id = 2
                turn.failure_code = "TEMP"
                turn.failure_retryable = True
                await db.commit()
            second = await _request(app, "POST", url, json=body)
        finally:
            get_settings.cache_clear()

    assert second.status_code == 409
    assert second.json() == {
        "detail": {"code": "OPENING_WINDOW_CLOSED", "retryable": False}
    }
    assert second.headers["x-chat-turn-id"] == turn_id
    assert calls == 2
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert (turn.status, turn.failure_code, turn.failure_retryable) == (
            StreamTurnStatus.FAILED,
            "TEMP",
            True,
        )
        assert (
            turn.generation_job_id,
            turn.generation_attempt,
            turn.terminal_event_id,
        ) == ("job-1", 1, 2)
        assert list(await db.scalars(select(ChattingHistory))) == []
