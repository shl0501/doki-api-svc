from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import logging
import time

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from app.api.deps import get_required_member_id
from app.api.schemas.chat_stream import ChatStreamRequest
from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.services.character import chat_svc
from app.services.chat_stream.capacity import ChatStreamCapacityExceeded, StreamLease
from app.services.chat_stream.context import StreamContext, resolve_stream_context
from app.services.chat_stream.ledger import ChatStreamLedger, ClientMessageIdReused
from app.services.chat_stream.persistence import apply_stream_frame
from app.services.chat_stream.recovery import ChatStreamRecovery
from app.services.chat_stream.sse import (
    frame_generation_job_id,
    frame_has_data_field,
    iter_sse_frames,
    public_frame_bytes,
)
from app.services.chat_stream.types import TERMINAL_STREAM_EVENTS
from app.services.chat_stream.upstream import (
    ChatStreamUnavailable,
    ManagedStreamingResponse,
    ManagedUpstream,
    is_temporary_chat_stream_status,
    safe_response_headers,
)


router = APIRouter(prefix="/api/v1", tags=["conversation-stream"])
logger = logging.getLogger(__name__)
_MAX_LAST_EVENT_ID = 2**63 - 1
_MAX_LAST_EVENT_ID_TEXT = str(_MAX_LAST_EVENT_ID)


@dataclass(slots=True)
class _RelayState:
    generation_job_id: str | None = None
    member_id: int | None = None
    character_id: int | None = None
    started_at: float = field(default_factory=time.monotonic)
    terminal: bool = False
    recovery_scheduled: bool = False
    last_event_id: int | None = None
    #: 정산을 걸려면 어느 판인지 알아야 한다. 재접속 경로도 같은 값을 싣는다.
    run_id: str | None = None


@dataclass(frozen=True, slots=True)
class _TurnBinding:
    turn_id: str
    user_message: str
    client_message_id: str
    run_id: str | None
    generation_job_id: str | None
    status: str
    created: bool


def _coded_error(
    status_code: int, code: str, *, headers: dict[str, str] | None = None
) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code}, headers=headers)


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
            )
        except ClientMessageIdReused as exc:
            raise _coded_error(
                status.HTTP_409_CONFLICT, "CLIENT_MESSAGE_ID_REUSED"
            ) from exc
        turn = result.turn
        await db.commit()
        return _TurnBinding(
            turn_id=turn.id,
            user_message=turn.user_message,
            client_message_id=turn.client_message_id,
            run_id=turn.chat_svc_run_id,
            generation_job_id=turn.generation_job_id,
            status=str(turn.status),
            created=result.created,
        )


async def _bind_run(binding: _TurnBinding, *, run_id: str) -> _TurnBinding:
    async with AsyncSessionLocal() as db:
        turn = await ChatStreamLedger.bind_run(
            db, turn_id=binding.turn_id, run_id=run_id
        )
        await db.commit()
        return _TurnBinding(
            turn_id=turn.id,
            user_message=turn.user_message,
            client_message_id=turn.client_message_id,
            run_id=turn.chat_svc_run_id,
            generation_job_id=turn.generation_job_id,
            status=str(turn.status),
            created=binding.created,
        )


async def _delete_unbound_turn(
    turn_id: str, *, updated_before: datetime | None = None
) -> bool:
    async with AsyncSessionLocal() as db:
        deleted = await ChatStreamLedger.delete_unbound(
            db, turn_id=turn_id, updated_before=updated_before
        )
        await db.commit()
        return deleted


async def _relay_raw(response) -> AsyncIterator[bytes]:
    async for chunk in response.aiter_raw():
        yield chunk


async def _relay_frames(
    managed: ManagedUpstream,
    *,
    turn_id: str,
    recovery: ChatStreamRecovery,
    max_frame_bytes: int,
    relay_state: _RelayState,
) -> AsyncIterator[bytes]:
    try:
        async for frame in iter_sse_frames(
            managed.response.aiter_raw(), max_frame_bytes=max_frame_bytes
        ):
            if not _frame_belongs_to_turn(frame, relay_state):
                continue
            terminal = await apply_stream_frame(AsyncSessionLocal, turn_id, frame)
            if frame.event in TERMINAL_STREAM_EVENTS and not terminal:
                continue
            if frame.event_id is not None:
                relay_state.last_event_id = max(
                    relay_state.last_event_id or frame.event_id, frame.event_id
                )
            frame_job_id = frame_generation_job_id(frame)
            if relay_state.generation_job_id is None and frame.event == "accepted":
                relay_state.generation_job_id = frame_job_id
            if terminal:
                relay_state.terminal = True
                # 마지막 턴의 대사가 다 나갔으면 판을 정산한다. chat-svc 는 챕터당
                # 10턴이고, 그 턴을 다 쓰면 판이 RESOLVING 에서 멈춘다 — 정산해야
                # PASS/FAIL 이 확정되고 다음 챕터가 열린다.
                #
                # **기다리지 않는다.** 정산은 수십 초짜리 4축 평가라, 기다리면
                # 마지막 대사가 그만큼 늦게 도착한다. 배경으로 돌린다.
                if frame.event == "output_ready" and relay_state.run_id:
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
                        "generation_job_id": relay_state.generation_job_id,
                        "event_id": relay_state.last_event_id,
                        "status": (
                            "failed"
                            if frame.event == "failed"
                            else "completed"
                        ),
                        "duration_ms": round(
                            (time.monotonic() - relay_state.started_at) * 1000, 1
                        ),
                    },
                )
            public = public_frame_bytes(frame)
            if public is not None:
                yield public
    finally:
        await _schedule_recovery_if_needed(
            recovery, turn_id=turn_id, relay_state=relay_state
        )


async def _schedule_recovery_if_needed(
    recovery: ChatStreamRecovery, *, turn_id: str, relay_state: _RelayState
) -> None:
    if not relay_state.terminal and not relay_state.recovery_scheduled:
        relay_state.recovery_scheduled = True
        logger.info(
            "chat stream disconnect",
            extra={
                "turn_id": turn_id,
                "member_id": relay_state.member_id,
                "character_id": relay_state.character_id,
                "generation_job_id": relay_state.generation_job_id,
                "event_id": relay_state.last_event_id,
                "status": "recovery_scheduled",
            },
        )
        recovery.schedule(turn_id)


def _frame_belongs_to_turn(frame, relay_state: _RelayState) -> bool:
    if not frame.event_id_valid:
        return False
    if not frame_has_data_field(frame.raw):
        return True
    job_id = frame_generation_job_id(frame)
    if job_id is None:
        return False
    if relay_state.generation_job_id is None:
        return frame.event == "accepted"
    return job_id == relay_state.generation_job_id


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


async def _open_or_raise(open_stream) -> ManagedUpstream:
    try:
        return await open_stream()
    except ChatStreamUnavailable as exc:
        raise _coded_error(
            status.HTTP_502_BAD_GATEWAY, "CHAT_STREAM_UNAVAILABLE"
        ) from exc


async def _open_events_or_raise(open_stream) -> ManagedUpstream:
    managed = await _open_or_raise(open_stream)
    if is_temporary_chat_stream_status(managed.response.status_code):
        try:
            await managed.aclose()
        except BaseException:
            pass
        raise _coded_error(
            status.HTTP_502_BAD_GATEWAY, "CHAT_STREAM_UNAVAILABLE"
        )
    return managed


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
                    headers={"Retry-After": "1"},
                )
        if binding.run_id is None:
            try:
                run_id = await chat_svc.ensure_run_for_stream(
                    member_id, context.character_id, context.chat_character_id
                )
            except ChatStreamUnavailable as exc:
                await _delete_unbound_turn(binding.turn_id)
                raise _coded_error(
                    status.HTTP_502_BAD_GATEWAY, "CHAT_STREAM_UNAVAILABLE"
                ) from exc
            except BaseException:
                await _delete_unbound_turn(binding.turn_id)
                raise
            if not run_id:
                await _delete_unbound_turn(binding.turn_id)
                raise _coded_error(
                    status.HTTP_502_BAD_GATEWAY, "CHAT_STREAM_UNAVAILABLE"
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
        managed = await _open_or_raise(
            lambda: upstream.open_message(
                member_id=member_id,
                run_id=binding.run_id,
                user_message=binding.user_message,
                client_message_id=binding.client_message_id,
                tts_client_id=body.tts_client_id,
            )
        )
        if managed.response.status_code != status.HTTP_200_OK:
            return _managed_response(
                managed,
                lease=lease,
                content=_relay_raw(managed.response),
                streaming=False,
            )
        relay_state = _RelayState(
            generation_job_id=binding.generation_job_id,
            member_id=member_id,
            character_id=context.character_id,
            run_id=binding.run_id,
        )
        return _managed_response(
            managed,
            lease=lease,
            content=_relay_frames(
                managed,
                turn_id=binding.turn_id,
                recovery=request.app.state.chat_stream_recovery,
                max_frame_bytes=get_settings().chat_stream_max_frame_bytes,
                relay_state=relay_state,
            ),
            turn_id=binding.turn_id,
            streaming=True,
            recovery=request.app.state.chat_stream_recovery,
            relay_state=relay_state,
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
) -> tuple[StreamContext, str, str | None]:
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
        return context, turn.chat_svc_run_id, turn.generation_job_id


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
        context, run_id, generation_job_id = await _owned_turn(
            member_id=member_id, character_ref=character_ref, turn_id=turn_id
        )
        upstream = request.app.state.chat_stream_upstream
        managed = await _open_events_or_raise(
            lambda: upstream.open_events(
                member_id=member_id, run_id=run_id, last_event_id=cursor
            )
        )
        if managed.response.status_code != status.HTTP_200_OK:
            return _managed_response(
                managed,
                lease=lease,
                content=_relay_raw(managed.response),
                streaming=False,
            )
        relay_state = _RelayState(
            generation_job_id=generation_job_id,
            member_id=member_id,
            character_id=context.character_id,
            run_id=run_id,
        )
        return _managed_response(
            managed,
            lease=lease,
            content=_relay_frames(
                managed,
                turn_id=turn_id,
                recovery=request.app.state.chat_stream_recovery,
                max_frame_bytes=get_settings().chat_stream_max_frame_bytes,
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
