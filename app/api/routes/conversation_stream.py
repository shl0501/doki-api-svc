from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import ClientDisconnect

from app.api import deps
from app.api.schemas.chat_stream import ChatStreamRequest, OpeningStreamRequest
from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.services.character import chat_svc
from app.services.common import admission_phases
from app.services.common import command_stages
from app.services.chat_stream.capacity import (
    ChatStreamCapacityExceeded,
    RequestLease,
    StreamLease,
)
from app.services.chat_stream.admission import (
    BoundAdmission,
    MessageBinding as _TurnBinding,
    admit_bound_message,
    message_binding as _turn_binding,
)
from app.services.chat_stream.context import (
    StreamContext,
    resolve_owned_turn,
    resolve_stream_context,
)
from app.services.chat_stream.ledger import (
    ChatStreamLedger,
    ClientMessageIdReused,
    GenerationIdentityConflict,
    InvalidLedgerTransition,
    UnfinishedTurnCapacityExceeded,
)
from app.services.chat_stream.opening_audio import (
    OpeningAudioResolver,
    resolve_frame_audio,
)
from app.services.chat_stream.persistence import terminal_is_applied
from app.services.chat_stream.retrieval import (
    reconcile_turns,
    refresh_for_dispatch,
)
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
from app.services.conversation import finalization
from app.services.observability.request_context import current_request_id
from app.services.common.db_work_budget import db_work_session

router = APIRouter(prefix="/api/v1", tags=["conversation-stream"])
logger = logging.getLogger(__name__)
_MAX_LAST_EVENT_ID = 2**63 - 1
_MAX_LAST_EVENT_ID_TEXT = str(_MAX_LAST_EVENT_ID)
_IMMUTABLE_RETRY_REJECTIONS = frozenset(
    {
        "IDEMPOTENCY_KEY_REUSED",
        "OPENING_WINDOW_CLOSED",
        "TURN_SUPERSEDED",
    }
)


@dataclass(slots=True)
class _RelayState:
    """중계 한 건이 들고 있는 프로세스 지역 상태.

    전부 로그·계약 검증용이다. 여기 있는 값은 어느 것도 정합성의 정본이 아니다.
    턴의 최종 결과는 Chat의 유한 조회에서 다시 읽을 수 있다.
    """

    contract: RelayContractState
    member_id: int | None = None
    character_id: int | None = None
    started_at: float = field(default_factory=time.monotonic)
    run_id: str | None = None


def _relay_state_for(
    binding: _TurnBinding,
    *,
    member_id: int,
    character_id: int,
    last_event_id: int = 0,
    replay: bool = False,
) -> _RelayState:
    # 이 턴의 번호를 알면 다른 턴의 프레임을 중계하지 않는다. 재생은 run 단위라
    # 오프닝(turnNo=0)과 앞선 턴들이 함께 흘러오고, 그 첫 프레임이 이 턴의 종류로
    # 재단되는 계약 검사에서 죽는다. 원장이 커밋한 번호가 그 신원이다 — 오프닝은 0 이라
    # 같은 규칙 하나로 덮인다. 아직 커밋 전(None)이면 가리지 않는다.
    expected_turn_no = binding.committed_turn_no
    return _RelayState(
        contract=RelayContractState(
            generation_job_id=binding.generation_job_id,
            attempt=binding.generation_attempt,
            execution_mode=binding.execution_mode,
            last_event_id=last_event_id,
            allow_next_attempt=binding.failure_retryable is True and binding.committed_turn_no is None,
            operation_kind=binding.operation_kind,
            expected_turn_no=expected_turn_no,
            replay=replay,
        ),
        member_id=member_id,
        character_id=character_id,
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
            retryable=True,
            headers={"Retry-After": "1"},
        ) from exc


async def _acquire_request_lease(request: Request) -> RequestLease:
    try:
        return await request.app.state.chat_stream_capacity.acquire_request()
    except ChatStreamCapacityExceeded as exc:
        raise _coded_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "CHAT_STREAM_CAPACITY_EXCEEDED",
            retryable=True,
            headers={"Retry-After": "1"},
        ) from exc


async def _promote_request_lease(lease: RequestLease):
    try:
        return await lease.promote_to_stream()
    except ChatStreamCapacityExceeded as exc:
        raise _coded_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "CHAT_STREAM_CAPACITY_EXCEEDED",
            retryable=True,
            headers={"Retry-After": "1"},
        ) from exc


async def _enter_binding_wait(lease: RequestLease) -> None:
    try:
        await lease.enter_binding_wait()
    except ChatStreamCapacityExceeded as exc:
        raise _coded_error(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "CHAT_STREAM_CAPACITY_EXCEEDED",
            retryable=True,
            headers={"Retry-After": "1"},
        ) from exc


async def _needs_binding_wait(context: StreamContext) -> bool:
    """Known call bindings validate in place without spending preparation quota."""
    if context.video_chatting_id is None:
        return True
    from app.models.chatting.call_finalization_intent import CallFinalizationIntent

    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        intent = await db.get(CallFinalizationIntent, context.video_chatting_id)
        return intent is None or intent.run_id is None


async def _resolve_context(
    *, member_id: int, character_ref: str
) -> StreamContext:
    with admission_phases.phase("context"):
        async with admission_phases.db_session(
            db_work_session(session_factory=AsyncSessionLocal), phase_name="resolve_context"
        ) as db:
            await finalization.begin_write(db)
            context = await resolve_stream_context(
                db, member_id=member_id, character_ref=character_ref
            )
            await db.commit()
            return context


async def _bound_admission(
    *, member_id: int, character_ref: str, body: ChatStreamRequest
) -> BoundAdmission | None:
    """Admit an already bound call message with one commit, or decline to.

    A decline leaves nothing behind: the read-only transaction is rolled back
    before the original resolve/admit/bind flow starts from the beginning.
    """
    from app.services.conversation.finalization_worker import _session

    with admission_phases.phase("admission_tx"):
        async with admission_phases.db_session(
            _session(AsyncSessionLocal), phase_name="bound_admission"
        ) as db:
            await finalization.begin_write(db)
            admission = await admit_bound_message(
                db, member_id=member_id, character_ref=character_ref, body=body
            )
            if admission is None:
                await db.rollback()
                return None
            await db.commit()
            return admission


async def _admit_turn(
    *,
    member_id: int,
    context: StreamContext,
    body: ChatStreamRequest,
) -> _TurnBinding:
    with admission_phases.phase("admission_tx"):
        return await _admit_turn_tx(member_id=member_id, context=context, body=body)


async def _admit_turn_tx(
    *,
    member_id: int,
    context: StreamContext,
    body: ChatStreamRequest,
) -> _TurnBinding:
    async with admission_phases.db_session(
        db_work_session(session_factory=AsyncSessionLocal), phase_name="admit_turn"
    ) as db:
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
            turn = result.turn
            if turn.chat_svc_run_id is None and turn.status == "failed":
                raise _coded_error(409, "CALL_FINALIZATION_IN_PROGRESS")
            retry_submitted = (
                not result.created
                and await ChatStreamLedger.mark_retry_submitted(db, turn=turn)
            )
        except ClientMessageIdReused as exc:
            raise _coded_error(
                status.HTTP_409_CONFLICT, "CLIENT_MESSAGE_ID_REUSED"
            ) from exc
        except UnfinishedTurnCapacityExceeded as exc:
            raise _coded_error(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "CHAT_STREAM_CAPACITY_EXCEEDED",
                headers={"Retry-After": "1"},
                retryable=True,
            ) from exc
        if retry_submitted:
            assert turn.chat_svc_run_id is not None
            await finalization.request_turn_recovery(db, turn=turn)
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
    with admission_phases.phase("admission_tx"):
        return await _admit_opening_tx(
            member_id=member_id, context=context, run_id=run_id
        )


async def _admit_opening_tx(
    *,
    member_id: int,
    context: StreamContext,
    run_id: str,
) -> _TurnBinding:
    async with admission_phases.db_session(
        db_work_session(session_factory=AsyncSessionLocal), phase_name="admit_opening"
    ) as db:
        try:
            result = await ChatStreamLedger.admit(
                db,
                member_id=member_id,
                character_id=context.character_id,
                chatting_room_id=context.chatting_room_id,
                client_message_id=_opening_client_message_id(run_id),
                user_message="",
                operation_kind=StreamOperationKind.OPENING,
                video_chatting_id=context.video_chatting_id,
            )
            if result.turn.chat_svc_run_id is None and result.turn.status == "failed":
                raise _coded_error(409, "CALL_FINALIZATION_IN_PROGRESS")
            if not result.created:
                await ChatStreamLedger.mark_retry_submitted(db, turn=result.turn)
        except ClientMessageIdReused as exc:
            raise _coded_error(
                status.HTTP_409_CONFLICT, "CLIENT_MESSAGE_ID_REUSED"
            ) from exc
        except UnfinishedTurnCapacityExceeded as exc:
            raise _coded_error(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "CHAT_STREAM_CAPACITY_EXCEEDED",
                headers={"Retry-After": "1"},
                retryable=True,
            ) from exc
        await db.commit()
        return _turn_binding(result.turn, created=result.created)


async def _bind_run(binding: _TurnBinding, *, run_id: str) -> _TurnBinding:
    from app.models.chatting.chat_stream_turn import ChatStreamTurn

    async with admission_phases.db_session(
        db_work_session(session_factory=AsyncSessionLocal), phase_name="bind_run_lookup"
    ) as db:
        turn = await db.get(ChatStreamTurn, binding.turn_id)
        if turn is None:
            # Expired unbound admission cleanup fenced this predispatch owner.
            raise _coded_error(
                409, "CHAT_STREAM_ADMISSION_IN_PROGRESS",
                headers={"Retry-After": "1"}, retryable=True,
            )
        member_id, character_id = turn.member_id, turn.character_id
        identity = await finalization.registered_run_identity(
            db, member_id=member_id, character_id=character_id, run_id=run_id
        )
    if identity is None:
        identity = await chat_svc.resolve_run_identity(member_id, character_id, run_id)
    if identity is None:
        raise _coded_error(502, "CHAT_STREAM_UNAVAILABLE", retryable=True)
    async with admission_phases.db_session(
        db_work_session(session_factory=AsyncSessionLocal), phase_name="bind_run_commit"
    ) as db:
        try:
            turn = await finalization.bind_admitted_run(
                db, turn_id=binding.turn_id, identity=identity
            )
            await db.commit()
            await finalization.assert_generation_allowed(db, run_id=run_id)
        except HTTPException:
            await finalization.request_closed_reference_cleanup(db, run_id=run_id)
            await db.commit()
            raise
        except LookupError as exc:
            raise _coded_error(
                409, "CHAT_STREAM_ADMISSION_IN_PROGRESS",
                headers={"Retry-After": "1"}, retryable=True,
            ) from exc
        return _turn_binding(turn, created=binding.created)


async def _delete_unbound_turn(
    turn_id: str, *, updated_before: datetime | None = None
) -> bool:
    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        deleted = await ChatStreamLedger.delete_unbound(
            db, turn_id=turn_id, updated_before=updated_before
        )
        await db.commit()
        return deleted


def _target_attempt(binding: _TurnBinding) -> int:
    if binding.status == "pending" and binding.failure_retryable is True:
        return binding.generation_attempt + 1
    return binding.generation_attempt or 1


async def _prepare_dispatch(binding: _TurnBinding) -> _TurnBinding:
    with admission_phases.phase("admission_tx"):
        return await _prepare_dispatch_tx(binding)


async def _prepare_dispatch_tx(binding: _TurnBinding) -> _TurnBinding:
    from app.services.conversation.finalization_worker import _session

    if binding.created:
        return binding
    # Pin this request before finite I/O. A failure learned from another
    # request's newer attempt does not authorize yet another retry here.
    ceiling = binding.generation_attempt or 1
    if binding.generation_attempt > 0 and (
        binding.status in ("pending", "streaming") or binding.failure_retryable is True
    ):
        ceiling += 1
    try:
        try:
            await refresh_for_dispatch(AsyncSessionLocal, turn_id=binding.turn_id)
        except HTTPException:
            # Prefer an existing end barrier and wake its cleanup even when
            # source lookup is unavailable. A successful READY refresh below
            # remains replayable after closure.
            await _assert_generation_allowed(binding, run_id=binding.run_id)
            raise
        async with admission_phases.db_session(
            _session(AsyncSessionLocal), phase_name="prepare_dispatch"
        ) as db:
            await finalization.lock_pair(db, binding.member_id, binding.character_id)
            turn = await ChatStreamLedger.lock_terminal(db, turn_id=binding.turn_id)
            if turn is None or (
                turn.member_id,
                turn.character_id,
                turn.chat_svc_run_id,
            ) != (
                binding.member_id,
                binding.character_id,
                binding.run_id,
            ):
                raise _coded_error(
                    503, "CHAT_STREAM_UNAVAILABLE", retryable=True,
                    headers={"Retry-After": "1"},
                )
            if turn.generation_attempt > ceiling or turn.status == "streaming":
                raise _coded_error(
                    409,
                    "GENERATION_IN_PROGRESS",
                    retryable=True,
                    headers={"Retry-After": "1"},
                )
            retry_submitted = (
                turn.generation_attempt < ceiling
                and await ChatStreamLedger.mark_retry_submitted(db, turn=turn)
            )
            refreshed = _turn_binding(turn, created=False)
            if _target_attempt(refreshed) > ceiling:
                raise _coded_error(
                    409,
                    "GENERATION_IN_PROGRESS",
                    retryable=True,
                    headers={"Retry-After": "1"},
                )
            if retry_submitted:
                await finalization.request_turn_recovery(db, turn=turn)
            await db.commit()
            return refreshed
    except UnfinishedTurnCapacityExceeded as exc:
        raise _coded_error(
            503,
            "CHAT_STREAM_CAPACITY_EXCEEDED",
            retryable=True,
            headers={"Retry-After": "1", "X-Chat-Turn-Id": binding.turn_id},
        ) from exc
    except HTTPException as exc:
        exc.headers = {**(exc.headers or {}), "X-Chat-Turn-Id": binding.turn_id}
        raise


async def _restore_immutable_retry_rejection(binding: _TurnBinding) -> None:
    if (
        binding.failure_retryable is not True
        or binding.generation_job_id is None
        or binding.terminal_event_id is None
    ):
        return
    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        await ChatStreamLedger.cancel_retry_submission(
            db,
            turn_id=binding.turn_id,
            generation_job_id=binding.generation_job_id,
            generation_attempt=binding.generation_attempt,
            terminal_event_id=binding.terminal_event_id,
        )
        await db.commit()


async def _assert_generation_allowed(binding: _TurnBinding, *, run_id: str) -> None:
    if binding.terminal_event_id is not None and (
        binding.status == "completed"
        or (binding.status == "failed" and (binding.failure_retryable is False or binding.committed_turn_no is not None))
    ):
        return  # Immutable terminal replay starts no generation.
    try:
        async with db_work_session(session_factory=AsyncSessionLocal) as db:
            await finalization.assert_generation_allowed(db, run_id=run_id)
    except HTTPException:
        # An end intent alone does not prove an old target command cannot
        # arrive. Confirmed remote closure retires its reservation in the sweep.
        async with db_work_session(session_factory=AsyncSessionLocal) as db:
            await finalization.request_closed_reference_cleanup(db, run_id=run_id)
            await db.commit()
        raise


async def _write_chip_to_ledger(
    normalized: NormalizedStreamFrame,
    *,
    relay_state: _RelayState,
    turn_id: str,
) -> None:
    """칩 하나를 회원×캐릭터 원장에 반영한다. 실패해도 중계는 막지 않는다.

    api-svc 가 점수의 원장이다. 중계는 칩을 앱까지 흘리면서 동시에 자기 원장에 절대
    점수를 남긴다. 둘은 한 동작이 아니다 — 원장 쓰기 실패는 삼켜 로그만 남기고 칩은
    그대로 간다. 여기서 예외를 올리면 게이지의 정본을 잃는 대신 화면의 칩까지 잃는다.

    세션은 `_reconcile_terminal` 과 같은 짧은 트랜잭션 하나다. 비로그인(`member_id is
    None`)은 원장이 없으므로 쓰지 않는다. `run_id` 도 함께 본다 — run 신원 없이는
    어느 run 의 점수인지 정할 수 없고, `None` 을 새 run 으로 오인하면 옛 점수를 지운다.
    """
    if (
        relay_state.member_id is None
        or relay_state.character_id is None
        or relay_state.run_id is None
    ):
        return
    data = normalized.data or {}
    affinity = data.get("affinity")
    turn_no = data.get("turnNo")
    if (
        not isinstance(affinity, dict)
        or not isinstance(turn_no, int)
        or isinstance(turn_no, bool)
    ):
        return
    from app.services.character.affinity_ledger import apply_turn_chip
    from app.services.conversation.finalization_worker import _session

    try:
        async with _session(AsyncSessionLocal) as db:
            await apply_turn_chip(
                db,
                member_id=relay_state.member_id,
                character_id=relay_state.character_id,
                run_id=relay_state.run_id,
                turn_no=turn_no,
                score=affinity.get("score"),
                target=affinity.get("target"),
            )
            await db.commit()
    except Exception:
        logger.warning(
            "chat stream affinity ledger write failed",
            extra={
                "turn_id": turn_id,
                "member_id": relay_state.member_id,
                "character_id": relay_state.character_id,
            },
            exc_info=True,
        )


async def _drain_late_chip(
    frames: AsyncIterator[ParsedSSEFrame],
    *,
    relay_state: _RelayState,
    turn_id: str,
) -> AsyncIterator[bytes]:
    """종단을 흘린 뒤 유예 동안만 더 읽어 칩을 기다린다.

    칩(assessment_ready)은 종단 뒤에 정상적으로 온다 — chat-svc 계약이 그렇게 적혀
    있고, 지금은 그 프레임이 종단에서 곧바로 닫혀 사라진다. 종단 뒤에 올 수 있는 것은
    칩 하나뿐이라, 다른 업무 이벤트가 오면 normalize_public_frame 이
    "event followed terminal" 로 죽는다 — 그 예외는 _relay_frames 가 삼키고 연결이
    닫힌다. 유예가 지나거나 업스트림이 끝나면 조용히 닫는다.
    """
    chip: bytes | None = None
    chip_frame: NormalizedStreamFrame | None = None
    try:
        async with asyncio.timeout(
            get_settings().chat_stream_assessment_grace_seconds
        ):
            async for frame in frames:
                normalized = normalize_public_frame(frame, relay_state.contract)
                if normalized.ignored:
                    continue
                if normalized.event is None:
                    # keepalive. 유예 동안 커넥션을 살려 두는 프레임이다.
                    yield normalized.raw
                    continue
                if normalized.event != "assessment_ready":
                    return
                chip = normalized.raw
                chip_frame = normalized
                break
    except TimeoutError:
        logger.debug(
            "chat stream assessment grace expired",
            extra={
                "turn_id": turn_id,
                "member_id": relay_state.member_id,
                "character_id": relay_state.character_id,
            },
        )
        return
    if chip is not None:
        # 유예 컨텍스트 밖에서 흘린다 — 느린 다운스트림 전송이 유예 만료로 끊기지 않게.
        # 원장 반영도 여기서 한다. 유예 안에서 하면 느린 DB 쓰기가 만료에 취소되어
        # 칩을 잃는다 — 원장 실패는 로그로 족하고 칩은 가야 한다.
        if chip_frame is not None:
            await _write_chip_to_ledger(
                chip_frame, relay_state=relay_state, turn_id=turn_id
            )
        yield chip


async def _relay_frames(
    frames: AsyncIterator[ParsedSSEFrame],
    *,
    turn_id: str,
    relay_state: _RelayState,
    first_frame: NormalizedStreamFrame | None = None,
    audio_resolver: OpeningAudioResolver | None = None,
) -> AsyncIterator[bytes]:
    """Validate and relay frames, resolving opening audio and terminal metadata.

    Opening ``output_ready`` frames carry a voice-svc asset reference, which is
    resolved to a public URL before relay. Terminal metadata is reconciled from
    Chat's finite result so API history keeps the source event timestamp.
    """

    async def _reconcile_terminal(frame: NormalizedStreamFrame) -> bool:
        from app.services.conversation.finalization_worker import _session

        try:
            if get_settings().chat_run_events_enabled and frame.run_event is not None:
                from app.services.conversation.run_event_application import apply_stream_receipt
                return await apply_stream_receipt(
                    AsyncSessionLocal, turn_id=turn_id, frame=frame,
                    member_id=relay_state.member_id, character_id=relay_state.character_id,
                    run_id=relay_state.run_id,
                )
            complete = await reconcile_turns(
                AsyncSessionLocal,
                member_id=relay_state.member_id,
                run_id=relay_state.run_id,
                turn_ids=[turn_id],
                strict=True,
            )
            if not complete:
                return False
            async with _session(AsyncSessionLocal) as db:
                return await terminal_is_applied(
                    db, turn_id=turn_id, frame=frame,
                    member_id=relay_state.member_id,
                    character_id=relay_state.character_id,
                    run_id=relay_state.run_id,
                )
        except Exception:
            # Leave the durable recovery intent intact. HTTP already started;
            # closing without a terminal lets the same immutable turn reconnect.
            logger.warning(
                "chat stream terminal apply unavailable",
                extra={"turn_id": turn_id},
                exc_info=True,
            )
            return False

    def _log_terminal(normalized: NormalizedStreamFrame) -> None:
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
                    "failed" if normalized.event == "failed" else "completed"
                ),
                "duration_ms": round(
                    (time.monotonic() - relay_state.started_at) * 1000, 1
                ),
            },
        )

    try:
        if first_frame is not None:
            # 준비된 오프닝은 첫 프레임이 곧 terminal 이다. 업스트림 EOF 를 기다리지
            # 않고 여기서 닫는다.
            if first_frame.terminal:
                if not await _reconcile_terminal(first_frame):
                    return
                _log_terminal(first_frame)
            yield first_frame.raw
            if first_frame.terminal:
                return
        async for frame in frames:
            normalized = normalize_public_frame(frame, relay_state.contract)
            if normalized.ignored:
                continue
            if normalized.event == "assessment_ready":
                # 계약상 칩은 종단 뒤에 오지만(_drain_late_chip), 어느 자리로 들어와도
                # 원장에는 같은 규칙으로 반영한다.
                await _write_chip_to_ledger(
                    normalized, relay_state=relay_state, turn_id=turn_id
                )
            if normalized.event == "output_ready":
                normalized = await resolve_frame_audio(
                    normalized, audio_resolver, turn_id=turn_id
                )
            if normalized.terminal:
                if not await _reconcile_terminal(normalized):
                    return
                _log_terminal(normalized)
                yield normalized.raw
                # 종단 뒤에도 칩은 온다. 유예 동안만 더 읽는다 — 칩을 만나면 그 자리에서
                # 닫는다. 이 자리에서 곧바로 닫으면 칩이 잘린다.
                async for late in _drain_late_chip(
                    frames, relay_state=relay_state, turn_id=turn_id
                ):
                    yield late
                return
            yield normalized.raw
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


async def _prepare_post_stream(
    managed: ManagedUpstream,
    *,
    max_frame_bytes: int,
    relay_state: _RelayState,
    audio_resolver: OpeningAudioResolver | None = None,
) -> tuple[AsyncIterator[ParsedSSEFrame], NormalizedStreamFrame]:
    """스트림의 identity 프레임을 확인한 뒤에야 StreamingResponse 가 HTTP 200 을 낼 수 있다.

    생성 턴은 `accepted` 가 그 프레임이다. 이미 준비된 오프닝(저작 첫 마디)은 생성
    시도가 없어 `output_ready` 하나로 끝나고, 그 프레임이 identity 를 세운다 —
    `normalize_public_frame` 이 오프닝에서만 그것을 허용하고 나머지는 거부한다.
    """
    frames = iter_sse_frames(
        managed.response.aiter_raw(), max_frame_bytes=max_frame_bytes
    )
    try:
        async for frame in frames:
            normalized = normalize_public_frame(frame, relay_state.contract)
            if normalized.ignored:
                continue
            if normalized.event is None:
                continue
            if normalized.event == "accepted":
                return frames, normalized
            if (
                normalized.event == "output_ready"
                and StreamOperationKind(relay_state.contract.operation_kind)
                is StreamOperationKind.OPENING
            ):
                # 준비된 오프닝의 음성 주소는 여기서 채운다 — 이 프레임이 곧 terminal 이라
                # `_relay_frames` 의 본문 루프를 타지 않는다.
                return frames, await resolve_frame_audio(normalized, audio_resolver)
            raise UpstreamProtocolError(
                "accepted must be the first business event"
            )
    except UpstreamProtocolError:
        raise
    except ValueError as exc:
        raise UpstreamProtocolError("invalid initial SSE frame") from exc
    raise UpstreamProtocolError("upstream ended before accepted")


async def _prepare_post_stream_until_disconnect(
    request: Request,
    managed: ManagedUpstream,
    *,
    max_frame_bytes: int,
    relay_state: _RelayState,
    audio_resolver: OpeningAudioResolver | None = None,
) -> tuple[AsyncIterator[ParsedSSEFrame], NormalizedStreamFrame]:
    preparation = asyncio.create_task(
        _prepare_post_stream(
            managed,
            max_frame_bytes=max_frame_bytes,
            relay_state=relay_state,
            audio_resolver=audio_resolver,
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


def _managed_response(
    managed: ManagedUpstream,
    *,
    lease: StreamLease,
    content: AsyncIterator[bytes],
    turn_id: str | None = None,
    streaming: bool,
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
    return ManagedStreamingResponse(
        content,
        status_code=managed.response.status_code,
        headers=headers,
        close_callbacks=[managed.aclose, lease.aclose],
        relay_observer=lease.relay_observer() if streaming else None,
    )


async def _cleanup_pre_response(
    managed: ManagedUpstream | None, lease: RequestLease | StreamLease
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
        if error.code in _IMMUTABLE_RETRY_REJECTIONS:
            await _restore_immutable_retry_rejection(binding)
        await lease.aclose()
        if (
            get_settings().chat_bound_run_admission_enabled
            and binding.run_id
            and error.code in {"RUN_NOT_FOUND", "CHAPTER_NOT_ACTIVE"}
        ):
            await chat_svc.enqueue_run(member_id, context.character_id, binding.run_id)
        return public_error_response(error, turn_id=binding.turn_id)
    relay_state = _relay_state_for(
        binding,
        member_id=member_id,
        character_id=context.character_id,
    )
    audio_resolver = _opening_audio_resolver(request)
    try:
        frames, accepted = await _prepare_post_stream_until_disconnect(
            request,
            managed,
            max_frame_bytes=get_settings().chat_stream_max_frame_bytes,
            relay_state=relay_state,
            audio_resolver=audio_resolver,
        )
        if accepted.attempt != _target_attempt(binding):
            raise UpstreamProtocolError("first frame does not match dispatched target attempt")
        if accepted.event == "accepted":
            await _record_stream_accepted(binding, relay_state, accepted)
    except ClientDisconnect:
        # 끊긴 쪽은 앱이다. pre-dispatch에 등록한 finalization sweep가 Chat의 유한
        # 결과를 확인하며, 앱은 `/turns/{id}/events` 로 다시 붙을 수도 있다.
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
    return _managed_response(
        managed,
        lease=lease,
        content=_relay_frames(
            frames,
            turn_id=binding.turn_id,
            relay_state=relay_state,
            first_frame=accepted,
            audio_resolver=audio_resolver,
        ),
        turn_id=binding.turn_id,
        streaming=True,
    )


async def _record_stream_accepted(binding, relay_state, frame):
    """Record the verified receipt before relay; only finite results create history.

    The shared short-transaction wrapper drains DB cancellation before returning
    the connection. A lost client response cannot undo a committed receipt.
    """
    if frame.attempt != _target_attempt(binding):
        raise UpstreamProtocolError("accepted does not match dispatched target attempt")
    if (
        binding.generation_job_id is not None
        and frame.attempt > binding.generation_attempt
        and (
            frame.generation_job_id != binding.generation_job_id
            or frame.data["executionMode"] != binding.execution_mode.value
        )
    ):
        raise UpstreamProtocolError("targeted retry changed generation identity")
    try:
        with admission_phases.phase("accepted_commit"):
            await _record_stream_accepted_tx(binding, relay_state, frame)
    except (GenerationIdentityConflict, InvalidLedgerTransition, ValueError) as exc:
        raise UpstreamProtocolError(
            "accepted receipt conflicts with current attempt"
        ) from exc


async def _record_stream_accepted_tx(binding, relay_state, frame):
    from app.services.conversation.finalization_worker import _session

    async with admission_phases.db_session(
        _session(AsyncSessionLocal), phase_name="record_accepted"
    ) as db:
        turn = await ChatStreamLedger.lock_terminal(db, turn_id=binding.turn_id)
        if turn is None or (
            turn.member_id,
            turn.character_id,
            turn.chat_svc_run_id,
        ) != (
            relay_state.member_id,
            relay_state.character_id,
            binding.run_id,
        ):
            raise UpstreamProtocolError("accepted receipt ownership conflicts")
        if turn.generation_attempt > frame.attempt and (
            turn.generation_job_id == frame.generation_job_id
            and turn.execution_mode == frame.data["executionMode"]
        ):
            raise _coded_error(
                409,
                "GENERATION_IN_PROGRESS",
                retryable=True,
                headers={"Retry-After": "1", "X-Chat-Turn-Id": binding.turn_id},
            )
        new_identity = (
            turn.generation_job_id,
            turn.generation_attempt,
            turn.execution_mode,
        ) != (
            frame.generation_job_id,
            frame.attempt,
            frame.data["executionMode"],
        )
        turn = await ChatStreamLedger.record_accepted(
            db,
            turn_id=turn.id,
            event_id=frame.event_id,
            generation_job_id=frame.generation_job_id,
            attempt=frame.attempt,
            execution_mode=GenerationExecutionMode(frame.data["executionMode"]),
        )
        if new_identity:
            await finalization.request_terminal_check(
                db, turn=turn, turn_no=frame.data["turnNo"]
            )
        await db.commit()


def _opening_audio_resolver(request: Request) -> OpeningAudioResolver:
    """lifespan 이 배선한 리졸버. 없으면(lifespan 없는 테스트) 설정만 보는 일회용 — 미설정이면 네트워크 없이 None."""
    resolver = getattr(request.app.state, "opening_audio_resolver", None)
    if resolver is None:
        resolver = OpeningAudioResolver(None, get_settings())
    return resolver


async def get_stream_member_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(deps.security),
) -> int:
    """deps.get_required_member_id 의 스트림판. 같은 검사를 하되 요청 세션(get_db)을 쓰지 않는다.

    이 모듈은 SSE 동안 DB 커넥션을 잡지 않으려고 단계마다 짧은 세션을 연다. 회원 존재
    확인도 같은 방식으로 한다 — get_db 로 열면 그 세션이 스트림이 끝날 때까지 커넥션을 점유한다.
    """
    member_id = deps.decode_member_id(credentials)
    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        exists = await deps.member_exists(db, member_id)
    if not exists:
        raise deps.unauthorized(deps.MISSING_MEMBER_MESSAGE)
    return member_id


@router.post("/conversations/{character_ref}/messages:stream")
async def stream_message(
    request: Request,
    character_ref: str,
    body: ChatStreamRequest,
    member_id: int = Depends(get_stream_member_id),
):
    if not get_settings().chat_stream_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)

    admission_phases.bind(current_request_id())
    # The request owner's segments are emitted from StreamCapacity, which can only
    # name the request that owns them if the handler binds its identity first.
    # run_id is unknown until admission binds one and stays null until then.
    command_stages.bind(request_id=current_request_id())
    request_lease = await _acquire_request_lease(request)
    lease: RequestLease | StreamLease = request_lease
    managed: ManagedUpstream | None = None
    try:
        admission = await _bound_admission(
            member_id=member_id, character_ref=character_ref, body=body
        )
        if admission is None:
            context = await _resolve_context(
                member_id=member_id, character_ref=character_ref
            )
            binding = await _admit_turn(
                member_id=member_id, context=context, body=body
            )
        else:
            context, binding = admission.context, admission.binding
        admission_phases.link(turn_id=binding.turn_id)
        command_stages.rebind(
            call_id=binding.video_chatting_id, run_id=binding.run_id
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
                if await _needs_binding_wait(context):
                    await _enter_binding_wait(request_lease)
                if binding.video_chatting_id is not None:
                    run_id = await chat_svc.ensure_run_for_call(
                        member_id, context.character_id, context.character_uid, binding.video_chatting_id
                    )
                else:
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

        binding = await _prepare_dispatch(binding)
        admission_phases.rebind(attempt=_target_attempt(binding))
        command_stages.rebind(run_id=binding.run_id, attempt=_target_attempt(binding))
        admission_phases.link(
            turn_id=binding.turn_id,
            generation_job_id=binding.generation_job_id,
            attempt=_target_attempt(binding),
        )
        if admission is None:
            # The single-commit path already evaluated this fence under the pair
            # lock in the same transaction that created and bound the turn, and
            # Chat re-checks admission when it accepts the turn.
            await _assert_generation_allowed(binding, run_id=binding.run_id)
        stream_lease = await _promote_request_lease(request_lease)
        lease = stream_lease
        upstream = request.app.state.chat_stream_upstream
        try:
            with stream_lease.upstream_segment():
                with admission_phases.phase("upstream_headers"):
                    managed = await upstream.open_message(
                        member_id=member_id,
                        run_id=binding.run_id,
                        user_message=body.message.strip(),
                        client_message_id=binding.client_message_id,
                        tts_client_id=body.tts_client_id,
                        target_attempt=_target_attempt(binding),
                    )
        except ChatStreamUnavailable:
            await stream_lease.aclose()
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
            lease=stream_lease,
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
    member_id: int = Depends(get_stream_member_id),
):
    # 오프닝 전용 롤아웃 게이트(CHAT_OPENING_STREAM_ENABLED)는 걷어냈다 — 롤아웃이
    # 끝난 뒤에도 영구 스위치로 남아 있었다. 킬스위치는 CHAT_STREAM_ENABLED 하나다.
    if not get_settings().chat_stream_enabled:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)

    command_stages.bind(request_id=current_request_id())
    request_lease = await _acquire_request_lease(request)
    lease: RequestLease | StreamLease = request_lease
    managed: ManagedUpstream | None = None
    try:
        context = await _resolve_context(
            member_id=member_id, character_ref=character_ref
        )
        command_stages.rebind(call_id=context.video_chatting_id)
        if await _needs_binding_wait(context):
            await _enter_binding_wait(request_lease)
        try:
            if context.video_chatting_id is not None:
                run_id = await chat_svc.ensure_run_for_call(
                    member_id, context.character_id, context.character_uid, context.video_chatting_id
                )
            else:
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
        binding = await _prepare_dispatch(binding)
        command_stages.rebind(run_id=binding.run_id, attempt=_target_attempt(binding))
        await _assert_generation_allowed(binding, run_id=run_id)
        stream_lease = await _promote_request_lease(request_lease)
        lease = stream_lease
        upstream = request.app.state.chat_stream_upstream
        try:
            with stream_lease.upstream_segment():
                managed = await upstream.open_opening(
                    member_id=member_id,
                    run_id=run_id,
                    client_message_id=binding.client_message_id,
                    tts_client_id=body.tts_client_id,
                    target_attempt=_target_attempt(binding),
                )
        except ChatStreamUnavailable:
            await stream_lease.aclose()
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
            lease=stream_lease,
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
    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        character, turn = await resolve_owned_turn(
            db,
            member_id=member_id,
            character_ref=character_ref,
            turn_id=turn_id,
        )
        context = StreamContext(
            character_id=character.id,
            character_uid=character.character_uid,
            character_handle=character.handle,
            chatting_room_id=turn.chatting_room_id,
            video_chatting_id=turn.video_chatting_id,
        )
        return context, _turn_binding(turn, created=False)


@router.get("/conversations/{character_ref}/turns/{turn_id}/events")
async def stream_events(
    request: Request,
    character_ref: str,
    turn_id: str,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    member_id: int = Depends(get_stream_member_id),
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
            replay=True,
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
                audio_resolver=_opening_audio_resolver(request),
            ),
            turn_id=turn_id,
            streaming=True,
        )
    except BaseException:
        await _cleanup_pre_response(managed, lease)
        raise
