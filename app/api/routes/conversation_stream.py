from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import logging
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from starlette.requests import ClientDisconnect

from app.api.deps import get_required_member_id
from app.api.schemas.chat_stream import ChatStreamRequest, OpeningStreamRequest
from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.services.character import chat_svc
from app.services.chat_stream.capacity import ChatStreamCapacityExceeded, StreamLease
from app.services.chat_stream.context import StreamContext, resolve_stream_context
from app.services.chat_stream.ledger import ChatStreamLedger, ClientMessageIdReused
from app.services.chat_stream.persistence import (
    TerminalPersistenceOutcome,
    persist_accepted,
    persist_ignored_cursor,
    persist_terminal,
)
from app.services.chat_stream.recovery import ChatStreamRecovery
from app.services.chat_stream.sse import iter_sse_frames, normalize_public_frame
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    NormalizedStreamFrame,
    ParsedSSEFrame,
    RelayContractState,
    StreamOperationKind,
    UpstreamProtocolError,
)
from app.services.chat_stream.upstream import (
    ChatStreamUnavailable,
    ManagedStreamingResponse,
    ManagedUpstream,
    NormalizedUpstreamError,
    normalize_upstream_error,
    public_error_response,
    safe_response_headers,
)


router = APIRouter(prefix="/api/v1", tags=["conversation-stream"])
logger = logging.getLogger(__name__)
_MAX_LAST_EVENT_ID = 2**63 - 1
_MAX_LAST_EVENT_ID_TEXT = str(_MAX_LAST_EVENT_ID)


@dataclass(slots=True)
class _RelayState:
    contract: RelayContractState
    member_id: int | None = None
    character_id: int | None = None
    started_at: float = field(default_factory=time.monotonic)
    accepted_persisted: bool = False
    terminal_persisted: bool = False
    recovery_scheduled: bool = False
    #: 정산을 걸려면 어느 판인지 알아야 한다. 재접속 경로도 같은 값을 싣는다.
    run_id: str | None = None


@dataclass(frozen=True, slots=True)
class _TurnBinding:
    turn_id: str
    user_message: str
    client_message_id: str
    operation_kind: StreamOperationKind
    run_id: str | None
    generation_job_id: str | None
    generation_attempt: int
    execution_mode: GenerationExecutionMode | None
    last_event_id: int
    failure_retryable: bool | None
    status: str
    created: bool


def _turn_binding(turn, *, created: bool) -> _TurnBinding:
    mode = (
        GenerationExecutionMode(turn.execution_mode)
        if turn.execution_mode is not None
        else None
    )
    return _TurnBinding(
        turn_id=turn.id,
        user_message=turn.user_message,
        client_message_id=turn.client_message_id,
        operation_kind=StreamOperationKind(turn.operation_kind),
        run_id=turn.chat_svc_run_id,
        generation_job_id=turn.generation_job_id,
        generation_attempt=turn.generation_attempt,
        execution_mode=mode,
        last_event_id=turn.last_event_id,
        failure_retryable=turn.failure_retryable,
        status=str(turn.status),
        created=created,
    )


def _relay_state_for(
    binding: _TurnBinding,
    *,
    member_id: int,
    character_id: int,
    last_event_id: int = 0,
    accepted_persisted: bool = False,
) -> _RelayState:
    return _RelayState(
        contract=RelayContractState(
            generation_job_id=binding.generation_job_id,
            attempt=binding.generation_attempt,
            execution_mode=binding.execution_mode,
            last_event_id=last_event_id,
            allow_next_attempt=binding.failure_retryable is True,
            operation_kind=binding.operation_kind,
        ),
        member_id=member_id,
        character_id=character_id,
        accepted_persisted=accepted_persisted,
        run_id=binding.run_id,
    )


def _coded_error(
    status_code: int,
    code: str,
    *,
    headers: dict[str, str] | None = None,
    retryable: bool = False,
) -> HTTPException:
    detail: dict[str, object] = {"code": code}
    if retryable:
        detail["retryable"] = True
    return HTTPException(status_code=status_code, detail=detail, headers=headers)


async def _acquire_lease(request: Request) -> StreamLease:
    try:
        return await request.app.state.chat_stream_capacity.acquire()
    except ChatStreamCapacityExceeded as exc:
        raise _coded_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "CHAT_STREAM_CAPACITY_EXCEEDED",
            headers={"Retry-After": "1"},
        ) from exc


async def _resolve_context(
    *, member_id: int, character_ref: str
) -> StreamContext:
    async with AsyncSessionLocal() as db:
        context = await resolve_stream_context(
            db, member_id=member_id, character_ref=character_ref
        )
        await db.commit()
        return context


async def _admit_turn(
    *,
    member_id: int,
    context: StreamContext,
    body: ChatStreamRequest,
) -> _TurnBinding:
    async with AsyncSessionLocal() as db:
        try:
            result = await ChatStreamLedger.admit(
                db,
                member_id=member_id,
                character_id=context.character_id,
                chatting_room_id=context.chatting_room_id,
                client_message_id=body.client_message_id,
                user_message=body.message,
                operation_kind=StreamOperationKind.MESSAGE,
            )
        except ClientMessageIdReused as exc:
            raise _coded_error(
                status.HTTP_409_CONFLICT, "CLIENT_MESSAGE_ID_REUSED"
            ) from exc
        turn = result.turn
        await db.commit()
        return _turn_binding(turn, created=result.created)


def _opening_client_message_id(run_id: str) -> str:
    if not run_id.strip():
        raise ValueError("run id must not be blank")
    digest = hashlib.sha256(run_id.encode("utf-8")).hexdigest()
    return f"opening:{digest}"


async def _admit_opening(
    *,
    member_id: int,
    context: StreamContext,
    run_id: str,
) -> _TurnBinding:
    async with AsyncSessionLocal() as db:
        try:
            result = await ChatStreamLedger.admit(
                db,
                member_id=member_id,
                character_id=context.character_id,
                chatting_room_id=context.chatting_room_id,
                client_message_id=_opening_client_message_id(run_id),
                user_message="",
                operation_kind=StreamOperationKind.OPENING,
            )
        except ClientMessageIdReused as exc:
            raise _coded_error(
                status.HTTP_409_CONFLICT, "CLIENT_MESSAGE_ID_REUSED"
            ) from exc
        await db.commit()
        return _turn_binding(result.turn, created=result.created)


async def _bind_run(binding: _TurnBinding, *, run_id: str) -> _TurnBinding:
    async with AsyncSessionLocal() as db:
        turn = await ChatStreamLedger.bind_run(
            db, turn_id=binding.turn_id, run_id=run_id
        )
        await db.commit()
        return _turn_binding(turn, created=binding.created)


async def _delete_unbound_turn(
    turn_id: str, *, updated_before: datetime | None = None
) -> bool:
    async with AsyncSessionLocal() as db:
        deleted = await ChatStreamLedger.delete_unbound(
            db, turn_id=turn_id, updated_before=updated_before
        )
        await db.commit()
        return deleted


async def _relay_frames(
    frames: AsyncIterator[ParsedSSEFrame],
    *,
    turn_id: str,
    relay_state: _RelayState,
    first_frame: NormalizedStreamFrame | None = None,
) -> AsyncIterator[bytes]:
    try:
        if first_frame is not None:
            yield first_frame.raw
        async for frame in frames:
            normalized = normalize_public_frame(frame, relay_state.contract)
            if normalized.ignored:
                await persist_ignored_cursor(AsyncSessionLocal, turn_id, normalized)
                continue
            if normalized.event == "accepted":
                await persist_accepted(AsyncSessionLocal, turn_id, normalized)
                relay_state.accepted_persisted = True
            elif normalized.terminal:
                persistence_outcome = await persist_terminal(
                    AsyncSessionLocal, turn_id, normalized
                )
                if persistence_outcome is TerminalPersistenceOutcome.REJECTED:
                    continue
                relay_state.terminal_persisted = True
                # 마지막 턴의 대사가 다 나갔으면 판을 정산한다. chat-svc 는 챕터당
                # 10턴이고, 그 턴을 다 쓰면 판이 RESOLVING 에서 멈춘다 — 정산해야
                # PASS/FAIL 이 확정되고 다음 챕터가 열린다.
                #
                # **기다리지 않는다.** 정산은 수십 초짜리 4축 평가라, 기다리면
                # 마지막 대사가 그만큼 늦게 도착한다. 배경으로 돌린다.
                if (
                    persistence_outcome is TerminalPersistenceOutcome.NEW
                    and frame.event == "output_ready"
                    and relay_state.run_id
                    and relay_state.contract.operation_kind
                    is StreamOperationKind.MESSAGE
                ):
                    chat_svc.schedule_finalize(
                        relay_state.member_id,
                        relay_state.character_id,
                        relay_state.run_id,
                        turn_no=(frame.data or {}).get("turnNo"),
                    )
                logger.info(
                    "chat stream terminal",
                    extra={
                        "turn_id": turn_id,
                        "member_id": relay_state.member_id,
                        "character_id": relay_state.character_id,
                        "generation_job_id": relay_state.contract.generation_job_id,
                        "attempt": relay_state.contract.attempt,
                        "execution_mode": (
                            relay_state.contract.execution_mode.value
                            if relay_state.contract.execution_mode is not None
                            else None
                        ),
                        "event_id": relay_state.contract.last_event_id,
                        "status": (
                            "failed"
                            if normalized.event == "failed"
                            else "completed"
                        ),
                        "duration_ms": round(
                            (time.monotonic() - relay_state.started_at) * 1000, 1
                        ),
                    },
                )
            yield normalized.raw
            if normalized.terminal:
                return
    except (UpstreamProtocolError, ValueError):
        logger.warning(
            "chat stream upstream protocol failure",
            extra={
                "turn_id": turn_id,
                "member_id": relay_state.member_id,
                "character_id": relay_state.character_id,
                "generation_job_id": relay_state.contract.generation_job_id,
                "attempt": relay_state.contract.attempt,
                "error_code": "UPSTREAM_PROTOCOL_ERROR",
            },
            exc_info=True,
        )
    except Exception:
        logger.error(
            "chat stream relay persistence failure",
            extra={"turn_id": turn_id, "error_code": "PLATFORM_PERSISTENCE_FAILED"},
        )


async def _prepare_post_stream(
    managed: ManagedUpstream,
    *,
    turn_id: str,
    max_frame_bytes: int,
    relay_state: _RelayState,
) -> tuple[AsyncIterator[ParsedSSEFrame], NormalizedStreamFrame]:
    """Persist accepted before a StreamingResponse can expose HTTP 200."""
    frames = iter_sse_frames(
        managed.response.aiter_raw(), max_frame_bytes=max_frame_bytes
    )
    try:
        async for frame in frames:
            normalized = normalize_public_frame(frame, relay_state.contract)
            if normalized.ignored:
                await persist_ignored_cursor(AsyncSessionLocal, turn_id, normalized)
                continue
            if normalized.event is None:
                continue
            if normalized.event != "accepted":
                raise UpstreamProtocolError(
                    "accepted must be the first business event"
                )
            await persist_accepted(AsyncSessionLocal, turn_id, normalized)
            relay_state.accepted_persisted = True
            return frames, normalized
    except UpstreamProtocolError:
        raise
    except ValueError as exc:
        raise UpstreamProtocolError("invalid initial SSE frame") from exc
    raise UpstreamProtocolError("upstream ended before accepted")


async def _prepare_post_stream_until_disconnect(
    request: Request,
    managed: ManagedUpstream,
    *,
    turn_id: str,
    max_frame_bytes: int,
    relay_state: _RelayState,
) -> tuple[AsyncIterator[ParsedSSEFrame], NormalizedStreamFrame]:
    preparation = asyncio.create_task(
        _prepare_post_stream(
            managed,
            turn_id=turn_id,
            max_frame_bytes=max_frame_bytes,
            relay_state=relay_state,
        )
    )
    disconnect = asyncio.create_task(_wait_for_disconnect(request))
    try:
        done, _ = await asyncio.wait(
            (preparation, disconnect),
            return_when=asyncio.FIRST_COMPLETED,
        )
        if disconnect in done:
            preparation.cancel()
            await asyncio.gather(preparation, return_exceptions=True)
            raise ClientDisconnect()
        return await preparation
    finally:
        for task in (preparation, disconnect):
            if not task.done():
                task.cancel()
        await asyncio.gather(preparation, disconnect, return_exceptions=True)


async def _wait_for_disconnect(request: Request) -> None:
    while True:
        message = await request.receive()
        if message["type"] == "http.disconnect":
            return


def _prestream_error_response(*, turn_id: str, code: str, status_code: int):
    return public_error_response(
        error=NormalizedUpstreamError(
            status_code=status_code,
            code=code,
            retryable=True,
        ),
        turn_id=turn_id,
    )


async def _schedule_recovery_if_needed(
    recovery: ChatStreamRecovery, *, turn_id: str, relay_state: _RelayState
) -> None:
    worker_attempt = (
        relay_state.accepted_persisted
        and relay_state.contract.execution_mode == GenerationExecutionMode.WORKER
    )
    if (
        worker_attempt
        and not relay_state.terminal_persisted
        and not relay_state.recovery_scheduled
    ):
        relay_state.recovery_scheduled = True
        logger.info(
            "chat stream disconnect",
            extra={
                "turn_id": turn_id,
                "member_id": relay_state.member_id,
                "character_id": relay_state.character_id,
                "generation_job_id": relay_state.contract.generation_job_id,
                "attempt": relay_state.contract.attempt,
                "execution_mode": GenerationExecutionMode.WORKER.value,
                "event_id": relay_state.contract.last_event_id,
                "status": "recovery_scheduled",
            },
        )
        recovery.schedule(turn_id)


def _managed_response(
    managed: ManagedUpstream,
    *,
    lease: StreamLease,
    content: AsyncIterator[bytes],
    turn_id: str | None = None,
    streaming: bool,
    recovery: ChatStreamRecovery | None = None,
    relay_state: _RelayState | None = None,
) -> ManagedStreamingResponse:
    headers = safe_response_headers(managed.response.headers)
    # Canonical relay bytes are decoded and re-encoded, so upstream content
    # encoding cannot describe the downstream body.
    headers.pop("Content-Encoding", None)
    if streaming:
        headers.setdefault("Content-Type", "text/event-stream")
        headers["Cache-Control"] = "no-cache, no-transform"
        headers["X-Accel-Buffering"] = "no"
    if turn_id is not None:
        headers["X-Chat-Turn-Id"] = turn_id
    close_callbacks = [managed.aclose, lease.aclose]
    if recovery is not None and relay_state is not None and turn_id is not None:
        async def schedule_recovery() -> None:
            await _schedule_recovery_if_needed(
                recovery, turn_id=turn_id, relay_state=relay_state
            )

        close_callbacks.append(schedule_recovery)
    return ManagedStreamingResponse(
        content,
        status_code=managed.response.status_code,
        headers=headers,
        close_callbacks=close_callbacks,
    )


async def _cleanup_pre_response(
    managed: ManagedUpstream | None, lease: StreamLease
) -> None:
    try:
        if managed is not None:
            try:
                await managed.aclose()
            except BaseException:
                pass
    finally:
        try:
            await lease.aclose()
        except BaseException:
            pass


async def _relay_post_stream(
    request: Request,
    *,
    context: StreamContext,
    binding: _TurnBinding,
    managed: ManagedUpstream,
    lease: StreamLease,
    member_id: int,
):
    if managed.response.status_code != status.HTTP_200_OK:
        error = await normalize_upstream_error(managed)
        await lease.aclose()
        return public_error_response(error, turn_id=binding.turn_id)
    relay_state = _relay_state_for(
        binding,
        member_id=member_id,
        character_id=context.character_id,
    )
    try:
        frames, accepted = await _prepare_post_stream_until_disconnect(
            request,
            managed,
            turn_id=binding.turn_id,
            max_frame_bytes=get_settings().chat_stream_max_frame_bytes,
            relay_state=relay_state,
        )
    except ClientDisconnect:
        await _schedule_recovery_if_needed(
            request.app.state.chat_stream_recovery,
            turn_id=binding.turn_id,
            relay_state=relay_state,
        )
        raise
    except UpstreamProtocolError:
        logger.warning(
            "chat stream rejected before accepted",
            extra={
                "turn_id": binding.turn_id,
                "error_code": "UPSTREAM_PROTOCOL_ERROR",
            },
            exc_info=True,
        )
        await _cleanup_pre_response(managed, lease)
        return _prestream_error_response(
            turn_id=binding.turn_id,
            code="UPSTREAM_PROTOCOL_ERROR",
            status_code=status.HTTP_502_BAD_GATEWAY,
        )
    except Exception:
        logger.error(
            "chat stream accepted persistence failed",
            extra={
                "turn_id": binding.turn_id,
                "error_code": "PLATFORM_PERSISTENCE_FAILED",
            },
        )
        await _cleanup_pre_response(managed, lease)
        return _prestream_error_response(
            turn_id=binding.turn_id,
            code="PLATFORM_PERSISTENCE_FAILED",
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        )
    return _managed_response(
        managed,
        lease=lease,
        content=_relay_frames(
            frames,
            turn_id=binding.turn_id,
            relay_state=relay_state,
            first_frame=accepted,
        ),
        turn_id=binding.turn_id,
        streaming=True,
        recovery=request.app.state.chat_stream_recovery,
        relay_state=relay_state,
    )


@router.post("/conversations/{character_ref}/messages:stream")
async def stream_message(
    request: Request,
    character_ref: str,
    body: ChatStreamRequest,
    member_id: int = Depends(get_required_member_id),
):
    if not get_settings().chat_stream_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)

    lease = await _acquire_lease(request)
    managed: ManagedUpstream | None = None
    try:
        context = await _resolve_context(
            member_id=member_id, character_ref=character_ref
        )
        binding = await _admit_turn(
            member_id=member_id, context=context, body=body
        )
        if binding.run_id is None and not binding.created:
            stale_before = datetime.now(timezone.utc) - timedelta(
                seconds=get_settings().chat_svc_turn_timeout_seconds
            )
            reclaimed = await _delete_unbound_turn(
                binding.turn_id, updated_before=stale_before
            )
            if reclaimed:
                binding = await _admit_turn(
                    member_id=member_id, context=context, body=body
                )
            else:
                raise _coded_error(
                    status.HTTP_409_CONFLICT,
                    "CHAT_STREAM_ADMISSION_IN_PROGRESS",
                    headers={
                        "Retry-After": "1",
                        "X-Chat-Turn-Id": binding.turn_id,
                    },
                )
        if binding.run_id is None:
            try:
                run_id = await chat_svc.ensure_run_for_stream(
                    member_id, context.character_id, context.character_uid
                )
            except ChatStreamUnavailable as exc:
                await _delete_unbound_turn(binding.turn_id)
                raise _coded_error(
                    status.HTTP_502_BAD_GATEWAY,
                    "CHAT_STREAM_UNAVAILABLE",
                    retryable=True,
                ) from exc
            except BaseException:
                await _delete_unbound_turn(binding.turn_id)
                raise
            if not run_id:
                await _delete_unbound_turn(binding.turn_id)
                raise _coded_error(
                    status.HTTP_502_BAD_GATEWAY,
                    "CHAT_STREAM_UNAVAILABLE",
                    retryable=True,
                )
            try:
                binding = await _bind_run(binding, run_id=run_id)
            except BaseException:
                await _delete_unbound_turn(binding.turn_id)
                raise
        assert binding.run_id is not None
        logger.info(
            "chat stream admission",
            extra={
                "turn_id": binding.turn_id,
                "member_id": member_id,
                "character_id": context.character_id,
                "run_id": binding.run_id,
                "generation_job_id": binding.generation_job_id,
                "status": binding.status,
                "admitted": binding.created,
            },
        )

        upstream = request.app.state.chat_stream_upstream
        try:
            managed = await upstream.open_message(
                member_id=member_id,
                run_id=binding.run_id,
                user_message=binding.user_message,
                client_message_id=binding.client_message_id,
                tts_client_id=body.tts_client_id,
            )
        except ChatStreamUnavailable:
            await lease.aclose()
            return _prestream_error_response(
                turn_id=binding.turn_id,
                code="CHAT_STREAM_UNAVAILABLE",
                status_code=status.HTTP_502_BAD_GATEWAY,
            )
        return await _relay_post_stream(
            request,
            context=context,
            binding=binding,
            managed=managed,
            lease=lease,
            member_id=member_id,
        )
    except BaseException:
        await _cleanup_pre_response(managed, lease)
        raise


@router.post("/conversations/{character_ref}/opening:stream")
async def stream_opening(
    request: Request,
    character_ref: str,
    body: OpeningStreamRequest,
    member_id: int = Depends(get_required_member_id),
):
    settings = get_settings()
    if not settings.chat_stream_enabled or not settings.chat_opening_stream_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)

    lease = await _acquire_lease(request)
    managed: ManagedUpstream | None = None
    try:
        context = await _resolve_context(
            member_id=member_id, character_ref=character_ref
        )
        try:
            run_id = await chat_svc.ensure_run(
                member_id, context.character_id, context.character_uid
            )
        except ChatStreamUnavailable as exc:
            raise _coded_error(
                status.HTTP_502_BAD_GATEWAY,
                "CHAT_STREAM_UNAVAILABLE",
                retryable=True,
            ) from exc
        if not run_id:
            raise _coded_error(
                status.HTTP_502_BAD_GATEWAY,
                "CHAT_STREAM_UNAVAILABLE",
                retryable=True,
            )

        binding = await _admit_opening(
            member_id=member_id, context=context, run_id=run_id
        )
        if binding.run_id is None:
            try:
                binding = await _bind_run(binding, run_id=run_id)
            except BaseException:
                if binding.created:
                    await _delete_unbound_turn(binding.turn_id)
                raise
        elif binding.run_id != run_id:
            raise _coded_error(
                status.HTTP_409_CONFLICT, "CLIENT_MESSAGE_ID_REUSED"
            )

        logger.info(
            "chat stream admission",
            extra={
                "turn_id": binding.turn_id,
                "member_id": member_id,
                "character_id": context.character_id,
                "run_id": binding.run_id,
                "generation_job_id": binding.generation_job_id,
                "status": binding.status,
                "admitted": binding.created,
            },
        )
        upstream = request.app.state.chat_stream_upstream
        try:
            managed = await upstream.open_opening(
                member_id=member_id,
                run_id=run_id,
                client_message_id=binding.client_message_id,
                tts_client_id=body.tts_client_id,
            )
        except ChatStreamUnavailable:
            await lease.aclose()
            return _prestream_error_response(
                turn_id=binding.turn_id,
                code="CHAT_STREAM_UNAVAILABLE",
                status_code=status.HTTP_502_BAD_GATEWAY,
            )
        return await _relay_post_stream(
            request,
            context=context,
            binding=binding,
            managed=managed,
            lease=lease,
            member_id=member_id,
        )
    except BaseException:
        await _cleanup_pre_response(managed, lease)
        raise


def _parse_cursor(value: str | None) -> int:
    if value is None:
        return 0
    if not value or any(char not in "0123456789" for char in value):
        raise _coded_error(status.HTTP_400_BAD_REQUEST, "INVALID_LAST_EVENT_ID")
    normalized = value.lstrip("0")
    if not normalized:
        return 0
    if len(normalized) > len(_MAX_LAST_EVENT_ID_TEXT) or (
        len(normalized) == len(_MAX_LAST_EVENT_ID_TEXT)
        and normalized > _MAX_LAST_EVENT_ID_TEXT
    ):
        raise _coded_error(status.HTTP_400_BAD_REQUEST, "INVALID_LAST_EVENT_ID")
    return int(normalized)


async def _owned_turn(
    *, member_id: int, character_ref: str, turn_id: str
) -> tuple[StreamContext, _TurnBinding]:
    async with AsyncSessionLocal() as db:
        context = await resolve_stream_context(
            db, member_id=member_id, character_ref=character_ref
        )
        turn = await ChatStreamLedger.owned(
            db,
            turn_id=turn_id,
            member_id=member_id,
            character_id=context.character_id,
        )
        if turn is None or not turn.chat_svc_run_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="턴을 찾을 수 없습니다.",
            )
        return context, _turn_binding(turn, created=False)


@router.get("/conversations/{character_ref}/turns/{turn_id}/events")
async def stream_events(
    request: Request,
    character_ref: str,
    turn_id: str,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    member_id: int = Depends(get_required_member_id),
):
    cursor = _parse_cursor(last_event_id)
    lease = await _acquire_lease(request)
    managed: ManagedUpstream | None = None
    try:
        context, binding = await _owned_turn(
            member_id=member_id, character_ref=character_ref, turn_id=turn_id
        )
        assert binding.run_id is not None
        upstream = request.app.state.chat_stream_upstream
        try:
            managed = await upstream.open_events(
                member_id=member_id,
                run_id=binding.run_id,
                last_event_id=cursor,
            )
        except ChatStreamUnavailable:
            await lease.aclose()
            return _prestream_error_response(
                turn_id=turn_id,
                code="CHAT_STREAM_UNAVAILABLE",
                status_code=status.HTTP_502_BAD_GATEWAY,
            )
        if managed.response.status_code != status.HTTP_200_OK:
            error = await normalize_upstream_error(managed)
            managed = None
            await lease.aclose()
            return public_error_response(error, turn_id=turn_id)
        relay_state = _relay_state_for(
            binding,
            member_id=member_id,
            character_id=context.character_id,
            last_event_id=cursor,
            accepted_persisted=binding.generation_attempt > 0,
        )
        return _managed_response(
            managed,
            lease=lease,
            content=_relay_frames(
                iter_sse_frames(
                    managed.response.aiter_raw(),
                    max_frame_bytes=get_settings().chat_stream_max_frame_bytes,
                ),
                turn_id=turn_id,
                relay_state=relay_state,
            ),
            turn_id=turn_id,
            streaming=True,
            recovery=request.app.state.chat_stream_recovery,
            relay_state=relay_state,
        )
    except BaseException:
        await _cleanup_pre_response(managed, lease)
        raise
