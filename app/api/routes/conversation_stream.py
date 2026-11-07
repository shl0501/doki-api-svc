from __future__ import annotations

from app.api.deps import get_clients
from app.clients import ExternalClients
from app.services.character.chat_svc_http import ChatSvcClients
import asyncio
import hashlib
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Header, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import ClientDisconnect

from app.services.common.retry_after import RETRY_AFTER_SECONDS
from app.api import deps
from app.api.schemas.chat_stream import ChatStreamRequest, OpeningStreamRequest
from app.config import get_settings
from app.db.session import AsyncSessionLocal
from app.services.character import chat_svc
from app.services.auth.errors import MemberGone
from app.services.character.errors import CharacterNotFound
from app.services.character.run_open import RunOpenReason, RunOpenRejected
from app.services.conversation.call_aside import verified_asides, with_asides
from app.services.common import admission_phases
from app.services.common import command_stages
from app.services.chat_stream.accepted import record_stream_accepted
from app.services.chat_stream.capacity import (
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
    ChatStreamNotAvailable,
    StreamContext,
    resolve_owned_turn,
    resolve_stream_character,
    resolve_stream_context,
)
from app.services.chat_stream.errors import (
    AdmissionFenced,
    ChatStreamDisabled,
    ChatStreamRejected,
)
from app.services.chat_stream.ledger import (
    ChatStreamLedger,
    UnfinishedTurnCapacityExceeded,
)
from app.services.chat_stream import reconcile_schedule
from app.services.chat_stream.persistence import terminal_is_applied
from app.services.chat_stream.retrieval import (
    fence_unaccepted_attempt,
    reconcile_turns,
    refresh_for_dispatch,
)
from app.services.chat_stream.sse import (
    iter_sse_frames,
    normalize_public_frame,
    read_identity_frame,
)
from app.services.chat_stream.types import (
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
    normalize_upstream_error,
    public_error_response,
    safe_response_headers,
)
from app.services import web_free
from app.services.content_access import ContentAccessDenied
from app.services.credit import call_billing, chat_billing
from app.services.client_platform import client_is_web
from app.services.conversation import finalization
from app.services.conversation.errors import CallFinalizationInProgress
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


#: 운영 알림 대상. 나머지 이유는 정상 진행 상태라 INFO 로 남긴다.
_RUN_OPEN_WARNING_REASONS = frozenset(
    {RunOpenReason.CHAPTER_UNAVAILABLE, RunOpenReason.UPSTREAM_UNAVAILABLE}
)


def _log_run_open_rejected(exc: RunOpenRejected) -> None:
    """run 을 열지 못한 이유를 남긴다. 공개 응답은 예외가 정한다(`RunOpenRejected`, LLD-C §5)."""
    logger.log(
        logging.WARNING if exc.reason in _RUN_OPEN_WARNING_REASONS else logging.INFO,
        "chat_stream.open_rejected reason=%s run=%s chapter=%s upstream_status=%s cause=%s",
        exc.reason.value, exc.run_id, exc.chapter_uid, exc.upstream_status,
        exc.cause.value if exc.cause is not None else None,
    )


# 용량이 차면 `ChatStreamCapacityExceeded`(503 `{code, retryable}` + Retry-After)가 그대로 올라간다.


async def _acquire_lease(request: Request) -> StreamLease:
    return await request.app.state.chat_stream_capacity.acquire()


async def _acquire_request_lease(request: Request) -> RequestLease:
    return await request.app.state.chat_stream_capacity.acquire_request()


async def _promote_request_lease(lease: RequestLease):
    return await lease.promote_to_stream()


async def _enter_binding_wait(lease: RequestLease) -> None:
    await lease.enter_binding_wait()


async def _needs_binding_wait(context: StreamContext) -> bool:
    """Known call bindings validate in place without spending preparation quota."""
    if context.video_chatting_id is None:
        return True
    from app.models.chatting.call_finalization_intent import CallFinalizationIntent

    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        intent = await db.get(CallFinalizationIntent, context.video_chatting_id)
        return intent is None or intent.run_id is None


async def _guard_web_turn(
    *, member_id: int, character_ref: str, body: ChatStreamRequest
) -> None:
    """웹은 통화 중 턴만 받고, 오늘 통화 답장 수를 본다(`services.web_free`).

    입장(원장 행·run 바인딩)보다 먼저 본다 — 막을 턴이 원장에 남거나 용량을 잡으면 안 된다.
    통화 여부는 잠그지 않고 읽는다. 이 사이에 통화가 끝나도 입장이 다시 판정한다.
    앱이면 DB 를 열지도 않는다.
    """
    if not client_is_web():
        return
    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        character = await resolve_stream_character(
            db, character_ref=character_ref, member_id=member_id
        )
        call_id = await web_free.active_call_id(
            db, member_id=member_id, character_id=character.id
        )
        await web_free.guard_web_call_turn(
            db,
            member_id=member_id,
            call_id=call_id,
            client_message_id=body.client_message_id,
        )


async def _guard_call_credit(*, member_id: int, character_ref: str) -> None:
    """여자친구 통화의 이용권 확인(`services.credit.call_billing`). 모자라면 402 `INSUFFICIENT_CREDIT`.

    웹 상한(`_guard_web_turn`)과 같은 자리 — 입장(원장 행·run 바인딩)과 용량 획득보다 먼저 본다.
    산 1분이 지났으면 여기서 다음 1분을 사고 바로 커밋한다. 걸린 통화가 없으면 아무것도 하지 않는다.
    """
    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        try:
            character = await resolve_stream_character(
                db, character_ref=character_ref, member_id=member_id
            )
        except (ContentAccessDenied, CharacterNotFound, ChatStreamNotAvailable):
            # 캐릭터 거절(404·403·채팅 불가)은 원래 자리(`_resolve_context`)가 원래 순서로 낸다.
            return
        # 모자라면 `InsufficientCredit`(402). 세션을 닫으면서 롤백한다.
        await call_billing.guard_call_turn(
            db, member_id=member_id, character_id=character.id
        )
        await db.commit()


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
    *, member_id: int, character_ref: str, body: ChatStreamRequest,
    dispatch_claim: UUID | None = None,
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
                db, member_id=member_id, character_ref=character_ref, body=body,
                dispatch_claim=dispatch_claim,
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
    dispatch_claim: UUID | None = None,
) -> _TurnBinding:
    with admission_phases.phase("admission_tx"):
        return await _admit_turn_tx(
            member_id=member_id, context=context, body=body, dispatch_claim=dispatch_claim
        )


async def _admit_turn_tx(
    *,
    member_id: int,
    context: StreamContext,
    body: ChatStreamRequest,
    dispatch_claim: UUID | None = None,
) -> _TurnBinding:
    async with admission_phases.db_session(
        db_work_session(session_factory=AsyncSessionLocal), phase_name="admit_turn"
    ) as db:
        # 같은 id 다른 본문은 `ClientMessageIdReused`(409), 미완료 턴 한도는
        # `UnfinishedTurnCapacityExceeded`(503 + Retry-After)로 올라간다.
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
            raise ChatStreamRejected(409, "CALL_FINALIZATION_IN_PROGRESS")
        retry_submitted = (
            not result.created
            and await ChatStreamLedger.mark_retry_submitted(
                db, turn=turn, dispatch_claim=dispatch_claim
            )
        )
        if retry_submitted:
            assert turn.chat_svc_run_id is not None
            await finalization.request_turn_recovery(db, turn=turn)
        if result.created and turn.video_chatting_id is None:
            # 채팅방 메시지 값(`services.credit.chat_billing`). 턴을 새로 넣는 이 트랜잭션에서
            # 받는다 — 모자라면 롤백해 턴도 남지 않고 생성도 시작하지 않는다. 같은
            # client_message_id 의 재시도는 같은 턴이라(created=False) 다시 받지 않는다.
            # 통화 안의 턴은 분 과금(`call_billing`)이 받는다. 모자라면 `InsufficientCredit`(402).
            await chat_billing.charge_message(
                db, member_id=member_id, key=chat_billing.stream_key(turn.id)
            )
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
    dispatch_claim: UUID | None = None,
) -> _TurnBinding:
    with admission_phases.phase("admission_tx"):
        return await _admit_opening_tx(
            member_id=member_id, context=context, run_id=run_id,
            dispatch_claim=dispatch_claim,
        )


async def _admit_opening_tx(
    *,
    member_id: int,
    context: StreamContext,
    run_id: str,
    dispatch_claim: UUID | None = None,
) -> _TurnBinding:
    async with admission_phases.db_session(
        db_work_session(session_factory=AsyncSessionLocal), phase_name="admit_opening"
    ) as db:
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
            raise ChatStreamRejected(409, "CALL_FINALIZATION_IN_PROGRESS")
        if not result.created:
            await ChatStreamLedger.mark_retry_submitted(
                db, turn=result.turn, dispatch_claim=dispatch_claim
            )
        await db.commit()
        return _turn_binding(result.turn, created=result.created)


async def _bind_run(
    chat: ChatSvcClients,
    binding: _TurnBinding, *, run_id: str, dispatch_claim: UUID | None = None
) -> _TurnBinding:
    from app.models.chatting.chat_stream_turn import ChatStreamTurn

    async with admission_phases.db_session(
        db_work_session(session_factory=AsyncSessionLocal), phase_name="bind_run_lookup"
    ) as db:
        turn = await db.get(ChatStreamTurn, binding.turn_id)
        if turn is None:
            # Expired unbound admission cleanup fenced this predispatch owner.
            raise AdmissionFenced(binding.turn_id)
        member_id, character_id = turn.member_id, turn.character_id
        identity = await finalization.registered_run_identity(
            db, member_id=member_id, character_id=character_id, run_id=run_id
        )
    if identity is None:
        identity = await chat_svc.resolve_run_identity(chat, member_id, character_id, run_id)
    if identity is None:
        raise ChatStreamUnavailable("run identity unavailable")
    async with admission_phases.db_session(
        db_work_session(session_factory=AsyncSessionLocal), phase_name="bind_run_commit"
    ) as db:
        # 턴이 정리됐으면 `AdmissionFenced`(409 재시도 가능)가 올라간다.
        try:
            turn = await finalization.bind_admitted_run(
                db, turn_id=binding.turn_id, identity=identity,
                dispatch_claim=dispatch_claim,
            )
            await db.commit()
            await finalization.assert_generation_allowed(db, run_id=run_id)
        except CallFinalizationInProgress:
            await finalization.request_closed_reference_cleanup(db, run_id=run_id)
            await db.commit()
            raise
        return _turn_binding(turn, created=binding.created)


async def _delete_unbound_turn(
    turn_id: str, *, updated_before: datetime | None = None
) -> bool:
    async with db_work_session(session_factory=AsyncSessionLocal) as db:
        # 받은 채팅방 메시지 값은 지우는 쪽(원장)이 같은 트랜잭션에서 돌려준다.
        deleted = await ChatStreamLedger.delete_unbound(
            db, turn_id=turn_id, updated_before=updated_before
        )
        await db.commit()
        return deleted


def _target_attempt(binding: _TurnBinding) -> int:
    if binding.status == "pending" and binding.failure_retryable is True:
        return binding.generation_attempt + 1
    return binding.generation_attempt or 1


async def _prepare_dispatch(
    chat: ChatSvcClients,
    binding: _TurnBinding, *, dispatch_claim: UUID | None = None
) -> _TurnBinding:
    with admission_phases.phase("admission_tx"):
        return await _prepare_dispatch_tx(chat, binding, dispatch_claim=dispatch_claim)


async def _prepare_dispatch_tx(
    chat: ChatSvcClients,
    binding: _TurnBinding, *, dispatch_claim: UUID | None = None
) -> _TurnBinding:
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
            await refresh_for_dispatch(chat, AsyncSessionLocal, turn_id=binding.turn_id)
        except ChatStreamRejected:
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
                raise ChatStreamRejected(
                    503, "CHAT_STREAM_UNAVAILABLE", retryable=True,
                    headers={"Retry-After": RETRY_AFTER_SECONDS},
                )
            now = await finalization.database_now(db)
            if turn.generation_attempt > ceiling or turn.status == "streaming" or (
                # 다른 주인(디스패치 중인 요청, 또는 fence 할 수 있는 sweep)이 이 pending
                # 시도를 쥐고 있다. 지금 보내면 그쪽 fence 와 겹친다.
                turn.status == "pending"
                and reconcile_schedule.holds_foreign_claim(turn, now, dispatch_claim)
            ):
                raise ChatStreamRejected(
                    409,
                    "GENERATION_IN_PROGRESS",
                    retryable=True,
                    headers={"Retry-After": RETRY_AFTER_SECONDS},
                )
            retry_submitted = (
                turn.generation_attempt < ceiling
                and await ChatStreamLedger.mark_retry_submitted(
                    db, turn=turn, dispatch_claim=dispatch_claim
                )
            )
            if (
                dispatch_claim is not None
                and turn.status == "pending"
                and turn.reconcile_claim_token != dispatch_claim
            ):
                reconcile_schedule.claim_for_dispatch(turn, now, dispatch_claim)
            refreshed = _turn_binding(turn, created=False)
            if _target_attempt(refreshed) > ceiling:
                raise ChatStreamRejected(
                    409,
                    "GENERATION_IN_PROGRESS",
                    retryable=True,
                    headers={"Retry-After": RETRY_AFTER_SECONDS},
                )
            if retry_submitted:
                await finalization.request_turn_recovery(db, turn=turn)
            await db.commit()
            return refreshed
    except (
        UnfinishedTurnCapacityExceeded, ChatStreamRejected, CallFinalizationInProgress
    ) as exc:
        # 거절은 그대로 올리고 어느 턴인지만 헤더로 더한다.
        exc.headers["X-Chat-Turn-Id"] = binding.turn_id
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


async def _fence_unaccepted(
    chat: ChatSvcClients,
    binding: _TurnBinding, dispatch_claim: UUID | None = None
) -> None:
    """이 요청이 고른 시도가 `accepted` 로 이어지지 않았다 — Chat 에서 그 시도를 확정한다.

    응답 코드로는 "접수 안 됨"을 가릴 수 없다. 같은 시도를 다른 요청이 보내 다른
    레플리카에서 접수 중일 수 있다. fence 는 이미 접수된 시도는 그대로 돌려주고, 아니면
    retryable `GENERATION_NOT_ADMITTED` 로 닫는다. 어느 쪽이든 결과를 턴에 묶어 pending 으로
    남기지 않는다. 클라이언트가 받는 오류는 바꾸지 않는다. fence 가 실패하면 턴은 그대로
    두고 sweep 이 같은 시도를 다시 fence 한다.
    """
    # 끝난 턴의 재생은 새 시도를 보내지 않았다 — fence 할 것이 없다.
    if binding.status == "pending" and binding.run_id is not None:
        from app.services.conversation.finalization_worker import _session

        try:
            await fence_unaccepted_attempt(
                chat,
                lambda: _session(AsyncSessionLocal),
                turn_id=binding.turn_id,
                target_attempt=_target_attempt(binding),
            )
        except Exception:
            logger.warning(
                "chat stream attempt fence unavailable",
                extra={"turn_id": binding.turn_id, "attempt": _target_attempt(binding)},
                exc_info=True,
            )
    # 결과와 상관없이 쥐고 있던 claim 을 돌려준다. 묶였으면 이미 풀렸고, fence 가
    # 실패했으면 sweep 이 곧 이어받아 같은 시도를 fence 한다.
    await _release_dispatch(binding, dispatch_claim)


async def _release_dispatch(binding: _TurnBinding, dispatch_claim: UUID | None) -> None:
    """이 요청의 디스패치 claim 을 반납한다. 자기 토큰일 때만 풀린다."""
    if dispatch_claim is None:
        return
    from app.services.conversation.finalization_worker import _session

    try:
        await reconcile_schedule.release_dispatch(
            lambda: _session(AsyncSessionLocal), binding.turn_id, dispatch_claim
        )
    except Exception:
        # 반납을 못 해도 lease 가 끝나면 sweep 이 집는다.
        logger.warning(
            "chat stream dispatch claim release unavailable",
            extra={"turn_id": binding.turn_id},
            exc_info=True,
        )


async def _assert_generation_allowed(binding: _TurnBinding, *, run_id: str) -> None:
    if binding.terminal_event_id is not None and (
        binding.status == "completed"
        or (binding.status == "failed" and (binding.failure_retryable is False or binding.committed_turn_no is not None))
    ):
        return  # Immutable terminal replay starts no generation.
    try:
        async with db_work_session(session_factory=AsyncSessionLocal) as db:
            await finalization.assert_generation_allowed(db, run_id=run_id)
    except CallFinalizationInProgress:
        # An end intent alone does not prove an old target command cannot
        # arrive. Confirmed remote closure retires its reservation in the sweep.
        async with db_work_session(session_factory=AsyncSessionLocal) as db:
            await finalization.request_closed_reference_cleanup(db, run_id=run_id)
            await db.commit()
        raise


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
        # 칩 원장 반영은 이제 서버 인박스 경로(RunEventV1 ASSESSMENT_READY →
        # apply_run_event → apply_turn_chip)가 담당한다. 중계는 프레임만 흘린다.
        yield chip


async def _relay_frames(
    chat: ChatSvcClients,
    frames: AsyncIterator[ParsedSSEFrame],
    *,
    turn_id: str,
    relay_state: _RelayState,
    first_frame: NormalizedStreamFrame | None = None,
) -> AsyncIterator[bytes]:
    """Validate and relay frames, reconciling terminal metadata.

    Terminal metadata is reconciled from Chat's finite result so API history
    keeps the source event timestamp. Opening audio is not stitched here any
    more — the first line reaches the app over the voice line like every turn.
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
                chat,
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
) -> tuple[AsyncIterator[ParsedSSEFrame], NormalizedStreamFrame]:
    """스트림의 identity 프레임을 확인한 뒤에야 StreamingResponse 가 HTTP 200 을 낼 수 있다.

    생성 턴은 `accepted` 가 그 프레임이다. 이미 준비된 오프닝(저작 첫 마디)은 생성
    시도가 없어 `output_ready` 하나로 끝나고, 그 프레임이 identity 를 세운다 —
    `normalize_public_frame` 이 오프닝에서만 그것을 허용하고 나머지는 거부한다.
    """
    frames = iter_sse_frames(
        managed.response.aiter_raw(), max_frame_bytes=max_frame_bytes
    )
    return frames, await read_identity_frame(frames, relay_state.contract)


async def _prepare_post_stream_until_disconnect(
    request: Request,
    managed: ManagedUpstream,
    *,
    max_frame_bytes: int,
    relay_state: _RelayState,
) -> tuple[AsyncIterator[ParsedSSEFrame], NormalizedStreamFrame]:
    preparation = asyncio.create_task(
        _prepare_post_stream(
            managed,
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
    chat: ChatSvcClients,
    request: Request,
    *,
    context: StreamContext,
    binding: _TurnBinding,
    managed: ManagedUpstream,
    lease: StreamLease,
    member_id: int,
    dispatch_claim: UUID | None = None,
):
    if managed.response.status_code != status.HTTP_200_OK:
        error = await normalize_upstream_error(managed)
        if error.code in _IMMUTABLE_RETRY_REJECTIONS:
            await _restore_immutable_retry_rejection(binding)
        await lease.aclose()
        await _fence_unaccepted(chat, binding, dispatch_claim)
        if (
            get_settings().chat_bound_run_admission_enabled
            and binding.run_id
            and error.code in {"RUN_NOT_FOUND", "CHAPTER_NOT_ACTIVE"}
        ):
            await chat_svc.enqueue_run(chat, member_id, context.character_id, binding.run_id)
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
            max_frame_bytes=get_settings().chat_stream_max_frame_bytes,
            relay_state=relay_state,
        )
        if accepted.attempt != _target_attempt(binding):
            raise UpstreamProtocolError("first frame does not match dispatched target attempt")
        if accepted.event == "accepted":
            await _record_stream_accepted(binding, relay_state, accepted)
        else:
            # 준비된 오프닝은 accepted 없이 종단 하나다. 그 종단을 이 요청이 바로
            # 확인하므로(대상 reconcile 은 claim 을 존중한다) 먼저 돌려준다.
            await _release_dispatch(binding, dispatch_claim)
    except ClientDisconnect:
        # 끊긴 쪽은 앱이다. 업스트림을 먼저 닫아 Chat 이 생성을 거두게 한 뒤 그 시도를
        # 확정한다. 이미 접수됐으면 fence 는 그대로 돌려주고 sweep 이 종단을 묶는다.
        # 앱은 `/turns/{id}/events` 로 다시 붙을 수도 있다.
        await _cleanup_pre_response(managed, lease)
        await _fence_unaccepted(chat, binding, dispatch_claim)
        raise
    except UpstreamProtocolError as exc:
        # 응답 전이라 502 `{code: UPSTREAM_PROTOCOL_ERROR, retryable: true}` 로 나간다.
        logger.warning(
            "chat stream rejected before accepted",
            extra={
                "turn_id": binding.turn_id,
                "error_code": "UPSTREAM_PROTOCOL_ERROR",
            },
            exc_info=True,
        )
        await _cleanup_pre_response(managed, lease)
        await _fence_unaccepted(chat, binding, dispatch_claim)
        exc.headers["X-Chat-Turn-Id"] = binding.turn_id
        raise
    except Exception:
        await _cleanup_pre_response(managed, lease)
        await _fence_unaccepted(chat, binding, dispatch_claim)
        raise
    return _managed_response(
        managed,
        lease=lease,
        content=_relay_frames(
            chat,
            frames,
            turn_id=binding.turn_id,
            relay_state=relay_state,
            first_frame=accepted,
        ),
        turn_id=binding.turn_id,
        streaming=True,
    )


async def _record_stream_accepted(binding, relay_state, frame):
    """Record the verified receipt before relay; only finite results create history.

    The shared short-transaction wrapper drains DB cancellation before returning
    the connection. A lost client response cannot undo a committed receipt.
    """
    await record_stream_accepted(
        AsyncSessionLocal,
        binding,
        frame,
        member_id=relay_state.member_id,
        character_id=relay_state.character_id,
        target_attempt=_target_attempt(binding),
    )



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
        raise MemberGone()
    return member_id


@router.post("/conversations/{character_ref}/messages:stream")
async def stream_message(
    request: Request,
    character_ref: str,
    body: ChatStreamRequest,
    member_id: int = Depends(get_stream_member_id),
    clients: ExternalClients = Depends(get_clients),
):
    if not get_settings().chat_stream_enabled:
        raise ChatStreamDisabled()
    # 웹: 통화 밖 글 채팅은 403 TEXT_CHAT_DISABLED, 하루 답장 상한은 429.
    await _guard_web_turn(member_id=member_id, character_ref=character_ref, body=body)
    # 여자친구 통화의 크레딧이 떨어졌으면 402 — 턴을 원장에 남기기 전에 막는다.
    await _guard_call_credit(member_id=member_id, character_ref=character_ref)

    admission_phases.bind(current_request_id())
    # The request owner's segments are emitted from StreamCapacity, which can only
    # name the request that owns them if the handler binds its identity first.
    # run_id is unknown until admission binds one and stays null until then.
    command_stages.bind(request_id=current_request_id())
    request_lease = await _acquire_request_lease(request)
    lease: RequestLease | StreamLease = request_lease
    managed: ManagedUpstream | None = None
    fence_owed = False
    # 이 요청이 디스패치하는 시도의 소유 토큰. 턴을 sweep 에 보이게 하는 commit
    # (run 연결·재시도 표시)이 이 토큰으로 claim 을 함께 잡는다.
    dispatch_claim = uuid4()
    binding: _TurnBinding | None = None
    try:
        admission = await _bound_admission(
            member_id=member_id, character_ref=character_ref, body=body,
            dispatch_claim=dispatch_claim,
        )
        if admission is None:
            context = await _resolve_context(
                member_id=member_id, character_ref=character_ref
            )
            binding = await _admit_turn(
                member_id=member_id, context=context, body=body,
                dispatch_claim=dispatch_claim,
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
                    member_id=member_id, context=context, body=body,
                    dispatch_claim=dispatch_claim,
                )
            else:
                raise ChatStreamRejected(
                    status.HTTP_409_CONFLICT,
                    "CHAT_STREAM_ADMISSION_IN_PROGRESS",
                    headers={
                        "Retry-After": RETRY_AFTER_SECONDS,
                        "X-Chat-Turn-Id": binding.turn_id,
                    },
                )
        if binding.run_id is None:
            try:
                if await _needs_binding_wait(context):
                    await _enter_binding_wait(request_lease)
                if binding.video_chatting_id is not None:
                    run_id = await chat_svc.ensure_run_for_call(
                        clients.chat,
                        member_id, context.character_id, context.character_uid, binding.video_chatting_id
                    )
                else:
                    run_id = await chat_svc.ensure_run_for_stream(
                        clients.chat,
                        member_id, context.character_id, context.character_uid
                    )
            except BaseException as exc:
                # 거절(열 수 없는 이유 `RunOpenRejected`·스트림 없음·언어 없음)은 그대로 올라간다.
                if isinstance(exc, RunOpenRejected):
                    _log_run_open_rejected(exc)
                await _delete_unbound_turn(binding.turn_id)
                raise
            if not run_id:
                await _delete_unbound_turn(binding.turn_id)
                raise ChatStreamUnavailable("run id missing")
            try:
                binding = await _bind_run(
                    clients.chat,
                    binding, run_id=run_id, dispatch_claim=dispatch_claim
                )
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

        binding = await _prepare_dispatch(clients.chat, binding, dispatch_claim=dispatch_claim)
        # 이 요청이 시도를 골랐다. 보내기 전후로 실패하면 그 시도를 확정한다.
        fence_owed = True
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
        upstream = clients.chat_stream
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
                        # 원장(user_message·fingerprint)에는 들어가지 않고 여기서만 쓰인다.
                        # 먼저 건넨 한마디(서명 토큰)는 검증해 관찰의 asides 로 얹는다.
                        observation=with_asides(
                            body.observation,
                            verified_asides(body.asides, call_id=binding.video_chatting_id),
                        ),
                    )
        except ChatStreamUnavailable as exc:
            # 응답 전이다 — 502 `{code, retryable}` 에 턴 id 를 실어 올리고, 아래가 lease 를
            # 닫고 고른 시도를 fence 한다.
            exc.headers["X-Chat-Turn-Id"] = binding.turn_id
            raise
        fence_owed = False  # 여기부터는 중계가 accepted 전 실패를 스스로 fence 한다.
        return await _relay_post_stream(
            clients.chat,
            request,
            context=context,
            binding=binding,
            managed=managed,
            lease=stream_lease,
            member_id=member_id,
            dispatch_claim=dispatch_claim,
        )
    except BaseException as exc:
        await _cleanup_pre_response(managed, lease)
        if binding is not None:
            if fence_owed and isinstance(exc, Exception):
                await _fence_unaccepted(clients.chat, binding, dispatch_claim)
            else:
                # 취소·POST 전 실패도 claim 은 돌려준다. 못 돌려주면 lease 가 한도다.
                await _release_dispatch(binding, dispatch_claim)
        raise


@router.post("/conversations/{character_ref}/opening:stream")
async def stream_opening(
    request: Request,
    character_ref: str,
    body: OpeningStreamRequest,
    member_id: int = Depends(get_stream_member_id),
    clients: ExternalClients = Depends(get_clients),
):
    # 오프닝 전용 롤아웃 게이트(CHAT_OPENING_STREAM_ENABLED)는 걷어냈다 — 롤아웃이
    # 끝난 뒤에도 영구 스위치로 남아 있었다. 킬스위치는 CHAT_STREAM_ENABLED 하나다.
    if not get_settings().chat_stream_enabled:
        raise ChatStreamDisabled()
    await _guard_call_credit(member_id=member_id, character_ref=character_ref)

    command_stages.bind(request_id=current_request_id())
    request_lease = await _acquire_request_lease(request)
    lease: RequestLease | StreamLease = request_lease
    managed: ManagedUpstream | None = None
    fence_owed = False
    # 이 요청이 디스패치하는 시도의 소유 토큰. 턴을 sweep 에 보이게 하는 commit
    # (run 연결·재시도 표시)이 이 토큰으로 claim 을 함께 잡는다.
    dispatch_claim = uuid4()
    binding: _TurnBinding | None = None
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
                    clients.chat,
                    member_id, context.character_id, context.character_uid, context.video_chatting_id
                )
            else:
                run_id = await chat_svc.ensure_run(
                    clients.chat,
                    member_id, context.character_id, context.character_uid
                )
        except RunOpenRejected as exc:
            _log_run_open_rejected(exc)
            raise
        if not run_id:
            raise ChatStreamUnavailable("run id missing")

        # 이어하기 재진입: 사용자 발화가 쌓인 run 은 오프닝(턴 0)을 다시 읽지 않는다.
        liveness = await chat_svc.run_liveness(clients.chat, member_id, run_id)
        if isinstance(liveness.turns_used, int) and liveness.turns_used > 0:
            raise ChatStreamRejected(
                status.HTTP_409_CONFLICT, "OPENING_ALREADY_PLAYED"
            )

        binding = await _admit_opening(
            member_id=member_id, context=context, run_id=run_id,
            dispatch_claim=dispatch_claim,
        )
        if binding.run_id is None:
            try:
                binding = await _bind_run(
                    clients.chat,
                    binding, run_id=run_id, dispatch_claim=dispatch_claim
                )
            except BaseException:
                if binding.created:
                    await _delete_unbound_turn(binding.turn_id)
                raise
        elif binding.run_id != run_id:
            raise ChatStreamRejected(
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
        binding = await _prepare_dispatch(clients.chat, binding, dispatch_claim=dispatch_claim)
        fence_owed = True
        command_stages.rebind(run_id=binding.run_id, attempt=_target_attempt(binding))
        await _assert_generation_allowed(binding, run_id=run_id)
        stream_lease = await _promote_request_lease(request_lease)
        lease = stream_lease
        upstream = clients.chat_stream
        try:
            with stream_lease.upstream_segment():
                managed = await upstream.open_opening(
                    member_id=member_id,
                    run_id=run_id,
                    client_message_id=binding.client_message_id,
                    tts_client_id=body.tts_client_id,
                    target_attempt=_target_attempt(binding),
                )
        except ChatStreamUnavailable as exc:
            # 응답 전이다 — 턴 id 를 실어 올리고, 아래가 lease 를 닫고 시도를 fence 한다.
            exc.headers["X-Chat-Turn-Id"] = binding.turn_id
            raise
        fence_owed = False  # 여기부터는 중계가 accepted 전 실패를 스스로 fence 한다.
        return await _relay_post_stream(
            clients.chat,
            request,
            context=context,
            binding=binding,
            managed=managed,
            lease=stream_lease,
            member_id=member_id,
            dispatch_claim=dispatch_claim,
        )
    except BaseException as exc:
        await _cleanup_pre_response(managed, lease)
        if binding is not None:
            if fence_owed and isinstance(exc, Exception):
                await _fence_unaccepted(clients.chat, binding, dispatch_claim)
            else:
                # 취소·POST 전 실패도 claim 은 돌려준다. 못 돌려주면 lease 가 한도다.
                await _release_dispatch(binding, dispatch_claim)
        raise


def _parse_cursor(value: str | None) -> int:
    if value is None:
        return 0
    if not value or any(char not in "0123456789" for char in value):
        raise ChatStreamRejected(status.HTTP_400_BAD_REQUEST, "INVALID_LAST_EVENT_ID")
    normalized = value.lstrip("0")
    if not normalized:
        return 0
    if len(normalized) > len(_MAX_LAST_EVENT_ID_TEXT) or (
        len(normalized) == len(_MAX_LAST_EVENT_ID_TEXT)
        and normalized > _MAX_LAST_EVENT_ID_TEXT
    ):
        raise ChatStreamRejected(status.HTTP_400_BAD_REQUEST, "INVALID_LAST_EVENT_ID")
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
    clients: ExternalClients = Depends(get_clients),
):
    cursor = _parse_cursor(last_event_id)
    lease = await _acquire_lease(request)
    managed: ManagedUpstream | None = None
    try:
        context, binding = await _owned_turn(
            member_id=member_id, character_ref=character_ref, turn_id=turn_id
        )
        assert binding.run_id is not None
        upstream = clients.chat_stream
        try:
            managed = await upstream.open_events(
                member_id=member_id,
                run_id=binding.run_id,
                last_event_id=cursor,
            )
        except ChatStreamUnavailable as exc:
            # 응답 전이다 — 턴 id 를 실어 올리고, 아래가 lease 를 닫는다.
            exc.headers["X-Chat-Turn-Id"] = turn_id
            raise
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
                clients.chat,
                iter_sse_frames(
                    managed.response.aiter_raw(),
                    max_frame_bytes=get_settings().chat_stream_max_frame_bytes,
                ),
                turn_id=turn_id,
                relay_state=relay_state,
            ),
            turn_id=turn_id,
            streaming=True,
        )
    except BaseException:
        await _cleanup_pre_response(managed, lease)
        raise
