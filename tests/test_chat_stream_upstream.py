import asyncio
import json
from collections.abc import AsyncIterator

import httpx
import pytest
from starlette.requests import ClientDisconnect

from app.config import Settings
from app.services.chat_stream.upstream import (
    ChatStreamUnavailable,
    ChatSvcUpstream,
    ManagedStreamingResponse,
    ManagedUpstream,
    normalize_upstream_error,
    public_error_response,
    raw_proxy_response,
    safe_response_headers,
)


class ClosableStream(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]):
        self._chunks = chunks
        self.closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self._chunks:
            yield chunk

    async def aclose(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_normalized_upstream_busy_error_is_safe_and_closes():
    stream = ClosableStream([
        b'{"detail":{"error":{"code":"GENERATION_CAPACITY_EXCEEDED",'
        b'"retryable":true}}}'
    ])
    response = httpx.Response(429, headers={"Retry-After": "3"}, stream=stream)
    error = await normalize_upstream_error(ManagedUpstream(response))
    public = public_error_response(error, turn_id="turn-1")

    assert error.status_code == 429
    assert error.code == "GENERATION_CAPACITY_EXCEEDED"
    assert error.retryable is True
    assert error.retry_after == "3"
    assert public.headers["x-chat-turn-id"] == "turn-1"
    assert stream.closed is True


@pytest.mark.asyncio
async def test_unknown_upstream_error_maps_to_bounded_502_without_raw_body():
    private_values = (
        "PROVIDER_SECRET",
        "https://private.example/v1/run/42",
        "internal-token-value",
        "private user message",
    )
    raw = json.dumps(
        {
            "detail": {
                "error": {
                    "code": private_values[0],
                    "retryable": True,
                    "url": private_values[1],
                    "token": private_values[2],
                    "message": private_values[3],
                }
            }
        }
    ).encode()
    stream = ClosableStream([raw])
    error = await normalize_upstream_error(
        ManagedUpstream(httpx.Response(500, stream=stream))
    )
    public = public_error_response(error)

    assert error.status_code == 502
    assert error.code == "CHAT_STREAM_UNAVAILABLE"
    assert public.body == (
        b'{"detail":{"code":"CHAT_STREAM_UNAVAILABLE","retryable":true}}'
    )
    assert all(value.encode() not in public.body for value in private_values)
    assert stream.closed is True


@pytest.mark.asyncio
async def test_open_message_sends_trusted_headers_and_exact_json_aliases():
    captured: dict[str, object] = {}
    stream = ClosableStream([b"event: accepted\ndata: {}\n\n"])

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["json"] = json.loads(request.content)
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"}, stream=stream)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = Settings(
        _env_file=None,
        chat_svc_base_url="http://chat-svc.test",
        chat_svc_internal_token="internal-token",
        chat_svc_turn_timeout_seconds=12.5,
    )

    try:
        upstream = ChatSvcUpstream(client, settings)
        managed = await upstream.open_message(
            member_id=42,
            run_id="run_1",
            user_message="안녕",
            client_message_id="client_1",
            tts_client_id="ios_1",
        )

        assert captured["method"] == "POST"
        assert captured["url"] == "http://chat-svc.test/v1/runs/run_1/messages:stream"
        assert captured["json"] == {
            "userMessage": "안녕",
            "clientMessageId": "client_1",
            "ttsClientId": "ios_1",
        }
        headers = captured["headers"]
        assert isinstance(headers, dict)
        assert headers["accept"] == "text/event-stream"
        assert headers["content-type"] == "application/json"
        assert headers["x-user-id"] == "42"
        assert headers["x-rqc-internal-token"] == "internal-token"

        await managed.aclose()
        assert stream.closed is True
        assert client.is_closed is False
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_open_message_omits_none_tts_alias():
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["json"] = json.loads(request.content)
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=ClosableStream([]),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = Settings(_env_file=None, chat_svc_base_url="http://chat-svc.test")
    try:
        managed = await ChatSvcUpstream(client, settings).open_message(
            member_id=7,
            run_id="run_7",
            user_message="hello",
            client_message_id="client_7",
            tts_client_id=None,
        )
        await managed.aclose()
        assert captured["json"] == {
            "userMessage": "hello",
            "clientMessageId": "client_7",
        }
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_open_events_forwards_numeric_last_event_id_and_escapes_run_id_segment():
    captured: dict[str, object] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["last_event_id"] = request.headers.get("last-event-id")
        captured["content_type"] = request.headers.get("content-type")
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=ClosableStream([]),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = Settings(_env_file=None, chat_svc_base_url="http://chat-svc.test")
    try:
        managed = await ChatSvcUpstream(client, settings).open_events(
            member_id=77,
            run_id="run_?part/#fragment",
            last_event_id=8,
        )
        await managed.aclose()

        assert captured == {
            "method": "GET",
            "url": "http://chat-svc.test/v1/runs/run_%3Fpart%2F%23fragment/events",
            "last_event_id": "8",
            "content_type": None,
        }
    finally:
        await client.aclose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("last_event_id", "expected_header"),
    [(None, None), ("007", "007"), ("nonnumeric", "nonnumeric")],
)
async def test_open_events_preserves_legacy_last_event_id_values(
    last_event_id: str | None, expected_header: str | None
):
    captured: dict[str, str | None] = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["last_event_id"] = request.headers.get("last-event-id")
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            stream=ClosableStream([]),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = Settings(_env_file=None, chat_svc_base_url="http://chat-svc.test")
    try:
        managed = await ChatSvcUpstream(client, settings).open_events(
            member_id=42,
            run_id="run-1",
            last_event_id=last_event_id,
        )
        await managed.aclose()
    finally:
        await client.aclose()

    assert captured["last_event_id"] == expected_header


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "error_type",
    [
        httpx.ConnectError,
        httpx.ConnectTimeout,
        httpx.ReadError,
        httpx.WriteError,
        httpx.ProxyError,
        httpx.RemoteProtocolError,
        httpx.PoolTimeout,
    ],
)
async def test_open_stream_translates_connection_and_pool_failures(error_type):
    async def handler(request: httpx.Request) -> httpx.Response:
        raise error_type("chat-svc unavailable", request=request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = Settings(_env_file=None, chat_svc_base_url="http://chat-svc.test")
    try:
        with pytest.raises(ChatStreamUnavailable, match="chat-svc stream unavailable"):
            await ChatSvcUpstream(client, settings).open_events(
                member_id=42,
                run_id="run_1",
                last_event_id=0,
            )
        assert client.is_closed is False
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_open_stream_preserves_http_status_responses():
    async def handler(request: httpx.Request) -> httpx.Response:  # noqa: ARG001
        return httpx.Response(
            503,
            headers={"Content-Type": "application/json"},
            stream=ClosableStream([b'{"detail":"busy"}']),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    settings = Settings(_env_file=None, chat_svc_base_url="http://chat-svc.test")
    try:
        managed = await ChatSvcUpstream(client, settings).open_events(
            member_id=42,
            run_id="run_1",
            last_event_id=0,
        )
        assert managed.response.status_code == 503
        await managed.aclose()
    finally:
        await client.aclose()


def test_safe_response_headers_only_copies_approved_headers():
    headers = httpx.Headers(
        {
            "Content-Type": "application/json",
            "Content-Encoding": "gzip",
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "X-Request-Id": "request-1",
            "X-RQC-Internal-Token": "must-not-leak",
            "Transfer-Encoding": "chunked",
            "Content-Length": "999",
        }
    )

    assert safe_response_headers(headers) == {
        "Content-Type": "application/json",
        "Content-Encoding": "gzip",
        "Cache-Control": "no-cache",
        "X-Accel-Buffering": "no",
        "X-Request-Id": "request-1",
    }


async def test_raw_proxy_response_closes_upstream_after_normal_completion():
    stream = ClosableStream([b"first", b"second"])
    upstream = ManagedUpstream(
        httpx.Response(
            202,
            headers={"Content-Type": "text/event-stream", "Content-Length": "12"},
            stream=stream,
        )
    )
    response = raw_proxy_response(upstream, extra_headers={"X-Extra": "yes"})
    sent: list[dict[str, object]] = []

    async def send(message: dict[str, object]) -> None:
        sent.append(message)

    await response(
        {"type": "http", "asgi": {"spec_version": "2.4"}},
        lambda: None,
        send,
    )

    assert [message["body"] for message in sent if message["type"] == "http.response.body"] == [
        b"first",
        b"second",
        b"",
    ]
    assert sent[0]["status"] == 202
    assert response.headers["x-extra"] == "yes"
    assert "content-length" not in response.headers
    assert stream.closed is True


async def test_managed_response_closes_callbacks_when_disconnect_happens_before_iteration():
    callback_calls: list[str] = []
    response = ManagedStreamingResponse(
        _never_iterated(),
        status_code=200,
        close_callbacks=(lambda: _record_close(callback_calls),),
    )

    async def receive() -> dict[str, str]:
        return {"type": "http.disconnect"}

    async def send(message: dict[str, object]) -> None:
        raise OSError("downstream closed before body iteration")

    with pytest.raises(ClientDisconnect):
        await response(
            {"type": "http", "asgi": {"spec_version": "2.4"}},
            receive,
            send,
        )
    await response.aclose()

    assert callback_calls == ["closed"]


async def test_concurrent_response_close_callers_wait_for_one_cleanup():
    cleanup_started = asyncio.Event()
    allow_cleanup = asyncio.Event()
    callback_calls: list[str] = []

    async def close_callback() -> None:
        callback_calls.append("started")
        cleanup_started.set()
        await allow_cleanup.wait()
        callback_calls.append("finished")

    response = ManagedStreamingResponse(
        _never_iterated(),
        status_code=200,
        close_callbacks=(close_callback,),
    )
    first_close = asyncio.create_task(response.aclose())
    await cleanup_started.wait()
    second_close = asyncio.create_task(response.aclose())

    try:
        await asyncio.sleep(0)
        assert not second_close.done()
    finally:
        allow_cleanup.set()
        await asyncio.gather(first_close, second_close)

    assert callback_calls == ["started", "finished"]


async def _never_iterated() -> AsyncIterator[bytes]:
    raise AssertionError("body should not be iterated")
    yield b"unreachable"


async def _record_close(calls: list[str]) -> None:
    calls.append("closed")


@pytest.mark.parametrize("retry_after", ["3", "0", "invalid", None])
async def test_assessment_capacity_contract_preserves_503_code_and_positive_retry(retry_after):
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    response = httpx.Response(503, headers=headers, json={
        "detail": {"error": {"code": "ASSESSMENT_CAPACITY_EXCEEDED", "retryable": True}}
    })
    error = await normalize_upstream_error(ManagedUpstream(response))
    public = public_error_response(error)
    assert public.status_code == 503
    assert json.loads(public.body) == {"detail": {"code": "ASSESSMENT_CAPACITY_EXCEEDED", "retryable": True}}
    assert int(public.headers["retry-after"]) >= 1


async def test_assessment_capacity_consumer_fixture_matches_public_response():
    from pathlib import Path
    fixture = json.loads((Path(__file__).parent / "fixtures/contracts/assessment-capacity-exceeded.json").read_text())
    upstream = httpx.Response(fixture["status"], headers=fixture["headers"],
        json={"detail": {"error": fixture["body"]["detail"]}})
    response = public_error_response(await normalize_upstream_error(ManagedUpstream(upstream)))
    assert response.status_code == fixture["status"]
    assert json.loads(response.body) == fixture["body"]
    assert response.headers["Retry-After"] == fixture["headers"]["Retry-After"]


@pytest.mark.parametrize("operation", ["message", "opening"])
@pytest.mark.parametrize("target", [1, 2])
async def test_target_attempt_is_sent_as_private_integer_command(operation, target):
    captured = []

    async def handler(request):
        captured.append(json.loads(request.content))
        return httpx.Response(409, json={"detail": {"error": {"code": "GENERATION_IN_PROGRESS", "retryable": True}}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        upstream = ChatSvcUpstream(client, Settings(_env_file=None, chat_svc_base_url="http://chat.test"))
        kwargs = {"member_id": 42, "run_id": "run-1", "client_message_id": "same-id", "tts_client_id": None, "target_attempt": target}
        if operation == "message":
            kwargs["user_message"] = "hello"
        managed = await getattr(upstream, f"open_{operation}")(**kwargs)
        await managed.aclose()
    assert captured[0]["targetAttempt"] == target
    assert type(captured[0]["targetAttempt"]) is int
    assert "target_attempt" not in captured[0]
