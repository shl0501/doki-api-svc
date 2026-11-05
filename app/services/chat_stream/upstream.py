import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote

import httpx
from fastapi.responses import JSONResponse, StreamingResponse

from app.services.common.retry_after import RETRY_AFTER_SECONDS
from app.config import Settings
from app.errors import UpstreamFailure
from app.errors import ReasonedError
from app.services.chat_stream.relay_observer import RelayObserver
from app.services.observability.error_code import error_code_headers
from app.services.observability.request_context import outbound_request_id


class ChatStreamUnavailable(ReasonedError, UpstreamFailure, RuntimeError):
    """The chat-svc stream could not be opened. 502 `{code, retryable: true}`."""

    code = "CHAT_STREAM_UNAVAILABLE"
    detail_form = "object"
    fixed_extra = {"retryable": True}


class DevChatStreamUnavailable(UpstreamFailure):
    """개발용 원본 중계(`/api/v1/dev/chat`)가 chat-svc 스트림을 열지 못했다. 502 문장."""

    code = "CHAT_STREAM_UNAVAILABLE"
    default_message = "chat-svc stream unavailable"


async def open_dev_stream(opening: "Awaitable[ManagedUpstream]") -> "ManagedUpstream":
    """개발용 원본 중계의 스트림 열기. 못 열면 그 경로의 거절(502 문장)로 바꾼다."""
    try:
        return await opening
    except ChatStreamUnavailable as exc:
        raise DevChatStreamUnavailable() from exc


TEMPORARY_CHAT_STREAM_STATUSES = frozenset({408, 409, 425, 429})


def is_temporary_chat_stream_status(status_code: int) -> bool:
    return status_code in TEMPORARY_CHAT_STREAM_STATUSES or 500 <= status_code < 600


@dataclass(slots=True)
class ManagedUpstream:
    response: httpx.Response

    async def aclose(self) -> None:
        await self.response.aclose()


_SAFE_RESPONSE_HEADERS = (
    "Content-Type",
    "Content-Encoding",
    "Cache-Control",
    "X-Accel-Buffering",
    "X-Request-Id",
    "Retry-After",
)
_MAX_ERROR_BODY_BYTES = 16_384
_TRUSTED_PUBLIC_ERRORS = {
    (409, "GENERATION_IN_PROGRESS"): True,
    (409, "ASSESSMENT_BACKLOG"): True,
    (503, "ASSESSMENT_CAPACITY_EXCEEDED"): True,
    (409, "IDEMPOTENCY_KEY_REUSED"): False,
    (409, "TURN_SUPERSEDED"): False,
    (429, "GENERATION_CAPACITY_EXCEEDED"): True,
    (404, "CHAT_STREAM_NOT_AVAILABLE"): False,
    (409, "OPENING_WINDOW_CLOSED"): False,
}
CloseCallback = Callable[[], Awaitable[None]]


def safe_response_headers(headers: Mapping[str, str]) -> dict[str, str]:
    return {
        name: headers[name]
        for name in _SAFE_RESPONSE_HEADERS
        if name in headers
    }


@dataclass(frozen=True, slots=True)
class NormalizedUpstreamError:
    status_code: int
    code: str
    retryable: bool
    retry_after: str | None = None


async def normalize_upstream_error(
    upstream: ManagedUpstream,
) -> NormalizedUpstreamError:
    """Consume and close a non-200 response without exposing its raw body."""
    response = upstream.response
    try:
        body = bytearray()
        oversized = False
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > _MAX_ERROR_BODY_BYTES:
                oversized = True
                break
            body.extend(chunk)
        if oversized:
            return _unavailable_error()

        trusted = _parse_trusted_error(response.status_code, bytes(body))
        if trusted is None:
            return _unavailable_error()
        expected_retryable = _TRUSTED_PUBLIC_ERRORS[
            (response.status_code, trusted[0])
        ]
        if trusted[1] is not expected_retryable:
            return _unavailable_error()
        retry_after = None
        if expected_retryable:
            candidate = response.headers.get("Retry-After")
            if candidate is not None and _valid_retry_after(candidate):
                retry_after = candidate
        if trusted[0] == "ASSESSMENT_CAPACITY_EXCEEDED":
            if retry_after is None or not retry_after.isdecimal() or int(retry_after) < 1:
                retry_after = RETRY_AFTER_SECONDS
        elif trusted[0] == "GENERATION_CAPACITY_EXCEEDED" and (
            retry_after is None or (retry_after.isdecimal() and int(retry_after) < 1)
        ):
            retry_after = RETRY_AFTER_SECONDS
        return NormalizedUpstreamError(
            status_code=response.status_code,
            code=trusted[0],
            retryable=expected_retryable,
            retry_after=retry_after,
        )
    finally:
        await upstream.aclose()


def public_error_response(
    error: NormalizedUpstreamError,
    *,
    turn_id: str | None = None,
) -> JSONResponse:
    headers: dict[str, str] = {}
    if error.retry_after is not None:
        headers["Retry-After"] = error.retry_after
    if turn_id is not None:
        headers["X-Chat-Turn-Id"] = turn_id
    headers.update(error_code_headers(error.code))
    return JSONResponse(
        status_code=error.status_code,
        content={"detail": {"code": error.code, "retryable": error.retryable}},
        headers=headers,
    )


def _parse_trusted_error(
    status_code: int, body: bytes
) -> tuple[str, bool] | None:
    try:
        decoded = json.loads(body)
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(decoded, dict) or set(decoded) != {"detail"}:
        return None
    detail = decoded["detail"]
    if not isinstance(detail, dict) or set(detail) != {"error"}:
        return None
    error = detail["error"]
    if not isinstance(error, dict):
        return None
    code = error.get("code")
    retryable = error.get("retryable")
    if (
        not isinstance(code, str)
        or not isinstance(retryable, bool)
        or (status_code, code) not in _TRUSTED_PUBLIC_ERRORS
    ):
        return None
    # Chat's documented envelope includes private prose and, for these two
    # run-scoped errors, run metadata. Validate it without reflecting it.
    allowed_fields = {"code", "retryable", "message"}
    if code in {"GENERATION_IN_PROGRESS", "OPENING_WINDOW_CLOSED"}:
        allowed_fields.update({"runId", "turnUnchanged"})
    if set(error) - allowed_fields:
        return None
    if "message" in error and not isinstance(error["message"], str):
        return None
    if "runId" in error and (
        not isinstance(error["runId"], str) or not error["runId"]
    ):
        return None
    if "turnUnchanged" in error and not isinstance(error["turnUnchanged"], bool):
        return None
    return code, retryable


def _valid_retry_after(value: str) -> bool:
    if value.isascii() and value.isdecimal() and int(value) >= 0:
        return True
    try:
        return parsedate_to_datetime(value) is not None
    except (TypeError, ValueError, OverflowError):
        return False


def _unavailable_error() -> NormalizedUpstreamError:
    return NormalizedUpstreamError(
        status_code=502,
        code="CHAT_STREAM_UNAVAILABLE",
        retryable=True,
    )


class ManagedStreamingResponse(StreamingResponse):
    def __init__(
        self,
        content: AsyncIterator[bytes],
        *,
        close_callbacks: Iterable[CloseCallback] | None = None,
        relay_observer: RelayObserver | None = None,
        **kwargs,
    ):
        super().__init__(content, **kwargs)
        self._relay_observer = relay_observer
        self._abort_response = None
        self._close_callbacks = tuple(close_callbacks or ())
        self._close_lock = asyncio.Lock()
        self._close_task: asyncio.Task[None] | None = None

    async def stream_response(self, send) -> None:
        if self._relay_observer is None:
            await super().stream_response(send)
            return
        observer = self._relay_observer
        async with asyncio.timeout(observer.limits.send_timeout_seconds):
            await send({"type": "http.response.start", "status": self.status_code,
                        "headers": self.raw_headers})

        async def write(frame: bytes) -> None:
            await send({"type": "http.response.body", "body": frame, "more_body": True})

        reason = await observer.run(self.body_iterator, write)
        if reason != "eof" and self._abort_downstream():
            return
        async with asyncio.timeout(observer.limits.send_timeout_seconds):
            await send({"type": "http.response.body", "body": b"", "more_body": False})

    def _abort_downstream(self) -> bool:
        if self._abort_response is None:
            return False
        return self._abort_response()

    async def aclose(self) -> None:
        async with self._close_lock:
            if self._close_task is None:
                self._close_task = asyncio.create_task(self._run_close_callbacks())
            close_task = self._close_task

        await asyncio.shield(close_task)

    async def _run_close_callbacks(self) -> None:
        first_error: BaseException | None = None
        for callback in self._close_callbacks:
            try:
                await callback()
            except BaseException as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error

    async def __call__(self, scope, receive, send) -> None:
        if self._relay_observer is not None:
            extension = scope.get("extensions", {}).get("rqc.response_abort", {})
            if extension.get("version") == 1 and callable(extension.get("abort")):
                self._abort_response = extension["abort"]
        try:
            await super().__call__(scope, receive, send)
        except BaseException:
            self._abort_downstream()
            raise
        finally:
            try:
                await self.aclose()
            finally:
                self._abort_response = None


async def _relay(response: httpx.Response) -> AsyncIterator[bytes]:
    async for chunk in response.aiter_raw():
        yield chunk


def raw_proxy_response(
    upstream: ManagedUpstream,
    *,
    extra_headers: Mapping[str, str] | None = None,
) -> ManagedStreamingResponse:
    headers = safe_response_headers(upstream.response.headers)
    if extra_headers:
        headers.update(extra_headers)
    return ManagedStreamingResponse(
        _relay(upstream.response),
        status_code=upstream.response.status_code,
        headers=headers,
        close_callbacks=(upstream.aclose,),
    )


class ChatSvcUpstream:
    """Uses one injected lifespan-owned client for trusted chat-svc streams."""

    def __init__(self, client: httpx.AsyncClient, settings: Settings):
        self._client = client
        self._settings = settings

    async def open_message(
        self,
        *,
        member_id: int,
        run_id: str,
        user_message: str,
        client_message_id: str,
        tts_client_id: str | None,
        target_attempt: int | None = None,
        observation: dict[str, Any] | None = None,
    ) -> ManagedUpstream:
        payload: dict[str, Any] = {
            "userMessage": user_message,
            "clientMessageId": client_message_id,
        }
        if target_attempt is not None:
            payload["targetAttempt"] = target_attempt
        if tts_client_id is not None:
            payload["ttsClientId"] = tts_client_id
        if observation is not None:
            # 검사를 마친 관찰 계약 v1 객체를 그대로 싣는다(안의 필드명은 계약의 snake_case).
            # 없을 때는 키 자체를 빼서 관찰 없는 턴의 와이어가 예전과 바이트 단위로 같다.
            payload["observation"] = observation
        request = self._client.build_request(
            "POST",
            self._run_url(run_id, "messages:stream"),
            headers=self._request_headers(member_id, include_content_type=True),
            json=payload,
        )
        return await self._send(request)

    async def open_opening(
        self,
        *,
        member_id: int,
        run_id: str,
        client_message_id: str,
        tts_client_id: str | None,
        target_attempt: int | None = None,
    ) -> ManagedUpstream:
        payload: dict[str, str | int] = {"clientMessageId": client_message_id}
        if target_attempt is not None:
            payload["targetAttempt"] = target_attempt
        if tts_client_id is not None:
            payload["ttsClientId"] = tts_client_id
        request = self._client.build_request(
            "POST",
            self._run_url(run_id, "opening:stream"),
            headers=self._request_headers(member_id, include_content_type=True),
            json=payload,
        )
        return await self._send(request)

    async def open_events(
        self, *, member_id: int, run_id: str, last_event_id: int | str | None
    ) -> ManagedUpstream:
        headers = self._request_headers(member_id, include_content_type=False)
        if last_event_id is not None:
            headers["Last-Event-ID"] = str(last_event_id)
        request = self._client.build_request(
            "GET",
            self._run_url(run_id, "events"),
            headers=headers,
        )
        return await self._send(request)

    def _run_url(self, run_id: str, suffix: str) -> str:
        base = self._settings.chat_svc_base_url.rstrip("/")
        return f"{base}/v1/runs/{quote(run_id, safe='')}/{suffix}"

    def _request_headers(
        self, member_id: int, *, include_content_type: bool
    ) -> dict[str, str]:
        headers = {
            "Accept": "text/event-stream",
            "X-User-Id": str(member_id),
            "X-RQC-Internal-Token": self._settings.chat_svc_internal_token,
        }
        # 발단 요청의 상관관계 ID. 복구 재개처럼 요청 밖에서 열리는 스트림은
        # job-<uuid>(켜져 있을 때) 또는 생략 → chat-svc 가 자기 ID 를 만든다.
        if (request_id := outbound_request_id(
            job_fallback=self._settings.chat_svc_job_request_id_enabled
        )) is not None:
            headers["X-Request-Id"] = request_id
        if include_content_type:
            headers["Content-Type"] = "application/json"
        return headers

    async def _send(self, request: httpx.Request) -> ManagedUpstream:
        try:
            response = await self._client.send(request, stream=True)
        except (httpx.TransportError, httpx.PoolTimeout) as exc:
            raise ChatStreamUnavailable("chat-svc stream unavailable") from exc
        return ManagedUpstream(response)
