from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import StrEnum

from sqlalchemy import case, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.errors import Conflict
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services.chat_stream.reconcile_schedule import (
    claim_for_dispatch,
    invalidate,
    invalidation_values,
)
from app.errors import ReasonedError
from app.services.common.retry_after import RETRY_AFTER_SECONDS
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    StreamOperationKind,
    StreamTurnStatus,
)


@dataclass(frozen=True, slots=True)
class AdmitTurnResult:
    turn: ChatStreamTurn
    created: bool


class ClientMessageIdReused(ReasonedError, Conflict, ValueError):
    """같은 client_message_id 로 다른 본문이 왔다. 409 `{code}`."""

    code = "CLIENT_MESSAGE_ID_REUSED"
    detail_form = "object"


class InvalidLedgerTransition(Conflict, ValueError):
    """원장이 받을 수 없는 전이. chat-svc 내부 콜백 계약으로 409 `{"outcome": "rejected", "reason"}`."""

    code = "INVALID_LEDGER_TRANSITION"

    def __init__(self, reason: str) -> None:
        super().__init__(reason, detail={"outcome": "rejected", "reason": reason})


class UnfinishedTurnCapacityExceeded(ReasonedError):
    """The pair's durable unfinished-reference budget is exhausted.

    503 `{code: CHAT_STREAM_CAPACITY_EXCEEDED, retryable: true}` + `Retry-After`.
    """

    status_code = 503
    code = "CHAT_STREAM_CAPACITY_EXCEEDED"
    detail_form = "object"
    fixed_extra = {"retryable": True}
    fixed_headers = {"Retry-After": RETRY_AFTER_SECONDS}


async def _discard_unbound(db, *conditions) -> list[str]:
    """run 에 연결되지 않은 pending 턴을 지운다. 미연결 턴을 버리는 입구는 이것 하나다.

    생성에 들어가기 전에 버린 턴이라, 채팅방 메시지 값을 받았으면 같은 트랜잭션에서
    돌려준다(`services.credit.chat_billing`) — 답을 못 받았는데 값만 나가면 안 된다.
    받은 적 없으면 아무것도 안 한다. 지운 턴 id 를 낸다.
    """
    from app.services.credit import chat_billing

    deleted = (await db.scalars(
        delete(ChatStreamTurn).where(
            ChatStreamTurn.status == StreamTurnStatus.PENDING.value,
            ChatStreamTurn.chat_svc_run_id.is_(None),
            ChatStreamTurn.generation_job_id.is_(None),
            ChatStreamTurn.last_event_id == 0,
            *conditions,
        ).returning(ChatStreamTurn.id)
    )).all()
    for turn_id in deleted:
        await chat_billing.refund_message(db, key=chat_billing.stream_key(turn_id))
    return list(deleted)


async def _check_unfinished_capacity(db, member_id, character_id):
    from app.config import get_settings

    limit = get_settings().chat_stream_max_unfinished_per_pair
    at_limit = await db.scalar(
        select(ChatStreamTurn.id)
        .where(
            ChatStreamTurn.member_id == member_id,
            ChatStreamTurn.character_id == character_id,
            ChatStreamTurn.status.in_(("pending", "streaming")),
        )
        .offset(limit - 1)
        .limit(1)
    )
    if at_limit is not None:
        # Expiration is safe only for never-bound admissions: a slow owner must
        # still pass bind_admitted_run's pair-locked row-existence/state fence.
        # The existing same-ID retry path uses this same predispatch deletion.
        from app.services.conversation import finalization
        cutoff = await finalization.database_now(db) - timedelta(
            seconds=get_settings().chat_svc_turn_timeout_seconds
        )
        await _discard_unbound(
            db,
            ChatStreamTurn.member_id == member_id, ChatStreamTurn.character_id == character_id,
            ChatStreamTurn.generation_attempt == 0, ChatStreamTurn.execution_mode.is_(None),
            ChatStreamTurn.terminal_event_id.is_(None),
            ChatStreamTurn.created_at <= cutoff,
        )
        at_limit = await db.scalar(select(ChatStreamTurn.id).where(
            ChatStreamTurn.member_id == member_id, ChatStreamTurn.character_id == character_id,
            ChatStreamTurn.status.in_(("pending", "streaming")),
        ).offset(limit - 1).limit(1))
    if at_limit is not None:
        raise UnfinishedTurnCapacityExceeded


class AttemptBindingOutcome(StrEnum):
    CURRENT = "current"
    OBSOLETE = "obsolete"


class GenerationIdentityConflict(Conflict):
    """생성 신원(run·잡·시도)이 원장과 어긋난다. 409 `{code, message}`(message 는 이유)."""

    code = "GENERATION_IDENTITY_CONFLICT"
    detail_form = "object"


_CAPTURE_CALL = object()

_TERMINAL_STATUSES = frozenset({StreamTurnStatus.COMPLETED, StreamTurnStatus.FAILED})


def _touch(turn: ChatStreamTurn) -> None:
    turn.updated_at = datetime.now(timezone.utc)


def user_message_fingerprint(value: str) -> str:
    # chat-svc uses this whitespace canonicalization for generation identity.
    # Matching it keeps API retries and finite-result ownership checks aligned.
    return hashlib.sha256(" ".join(value.split()).encode()).hexdigest()


async def _get_turn(db: AsyncSession, turn_id: str) -> ChatStreamTurn:
    turn = await db.get(ChatStreamTurn, turn_id)
    if turn is None:
        raise LookupError(turn_id)
    return turn


class ChatStreamLedger:
    @staticmethod
    async def lookup(
        db: AsyncSession,
        *,
        member_id: int,
        character_id: int,
        chatting_room_id: int,
        client_message_id: str,
        user_message: str,
        operation_kind: StreamOperationKind = StreamOperationKind.MESSAGE,
    ) -> AdmitTurnResult | None:
        operation_kind = StreamOperationKind(operation_kind)
        normalized_id = client_message_id.strip()
        normalized_message = user_message.strip()
        existing = await db.scalar(
            select(ChatStreamTurn).where(
                ChatStreamTurn.member_id == member_id,
                ChatStreamTurn.client_message_id == normalized_id,
            )
        )
        if existing is None:
            return None
        same_message = (
            existing.user_message_fingerprint == user_message_fingerprint(normalized_message)
            if existing.user_message_fingerprint is not None
            else existing.user_message == normalized_message
        )
        if (
            existing.character_id != character_id
            or existing.chatting_room_id != chatting_room_id
            or not same_message
            or existing.operation_kind != operation_kind
        ):
            raise ClientMessageIdReused(normalized_id)
        return AdmitTurnResult(existing, False)

    @staticmethod
    async def admit(
        db: AsyncSession,
        *,
        member_id: int,
        character_id: int,
        chatting_room_id: int,
        client_message_id: str,
        user_message: str,
        operation_kind: StreamOperationKind = StreamOperationKind.MESSAGE,
        video_chatting_id: int | None | object = _CAPTURE_CALL,
    ) -> AdmitTurnResult:
        from app.services.conversation import finalization
        await finalization.lock_pair(db, member_id, character_id)
        operation_kind = StreamOperationKind(operation_kind)
        normalized_id = client_message_id.strip()
        normalized_message = user_message.strip()
        existing = await ChatStreamLedger.lookup(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=chatting_room_id,
            client_message_id=normalized_id,
            user_message=normalized_message,
            operation_kind=operation_kind,
        )
        if existing is not None:
            return existing
        await _check_unfinished_capacity(db, member_id, character_id)
        if video_chatting_id is _CAPTURE_CALL:
            video_chatting_id = await finalization.capture_admitted_call(db, member_id=member_id, character_id=character_id)
        if video_chatting_id is not None:
            await finalization.assert_call_admission_allowed(
                db, member_id=member_id, character_id=character_id, call_id=video_chatting_id,
            )
        turn = ChatStreamTurn(
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=chatting_room_id,
            client_message_id=normalized_id,
            user_message="",
            user_message_fingerprint=user_message_fingerprint(normalized_message),
            operation_kind=operation_kind,
            status=StreamTurnStatus.PENDING,
            video_chatting_id=video_chatting_id,
        )
        if db.get_bind().dialect.name == "postgresql":
            # The pair lock orders admissions across replicas. Stamp the INSERT
            # using its execution time, not a host or transaction-start clock;
            # RETURNING loads the value without another database round trip.
            turn.created_at = func.clock_timestamp()
        try:
            async with db.begin_nested():
                db.add(turn)
                await db.flush()
        except IntegrityError:
            existing = await ChatStreamLedger.lookup(
                db,
                member_id=member_id,
                character_id=character_id,
                chatting_room_id=chatting_room_id,
                client_message_id=normalized_id,
                user_message=normalized_message,
                operation_kind=operation_kind,
            )
            if existing is None:
                raise
            return existing
        return AdmitTurnResult(turn, True)

    @staticmethod
    async def bind_run(db: AsyncSession, *, turn_id: str, run_id: str) -> ChatStreamTurn:
        turn = await _get_turn(db, turn_id)
        if turn.chat_svc_run_id not in (None, run_id):
            raise GenerationIdentityConflict("turn run identity conflicts")
        turn.chat_svc_run_id = run_id
        invalidate(turn)
        _touch(turn)
        await db.flush()
        return turn

    @staticmethod
    async def mark_retry_submitted(
        db: AsyncSession, *, turn: ChatStreamTurn, dispatch_claim=None
    ) -> bool:
        """Make an authorized retry sweepable before remote dispatch.

        The last failed attempt identity stays intact until Chat confirms the
        next attempt. `pending` plus the retained retryable failure is the
        durable marker that reconciliation must wait for a newer attempt.
        A dispatching request passes its claim token: the sweep then waits for
        that request instead of fencing the attempt it is about to send.
        """
        from app.services.conversation import finalization

        await finalization.lock_pair(db, turn.member_id, turn.character_id)
        await db.refresh(turn, with_for_update=True)
        if not (
            turn.status == StreamTurnStatus.FAILED.value
            and turn.failure_retryable is True
            and turn.committed_turn_no is None
        ):
            return False
        if turn.chat_svc_run_id is not None:
            await finalization.assert_generation_allowed(db, run_id=turn.chat_svc_run_id)
        await _check_unfinished_capacity(db, turn.member_id, turn.character_id)
        turn.status = StreamTurnStatus.PENDING
        if dispatch_claim is None:
            invalidate(turn)
        else:
            claim_for_dispatch(turn, await finalization.database_now(db), dispatch_claim)
        _touch(turn)
        await db.flush()
        return True

    @staticmethod
    async def cancel_retry_submission(
        db: AsyncSession,
        *,
        turn_id: str,
        generation_job_id: str,
        generation_attempt: int,
        terminal_event_id: int,
    ) -> bool:
        result = await db.execute(
            update(ChatStreamTurn)
            .where(
                ChatStreamTurn.id == turn_id,
                ChatStreamTurn.status == StreamTurnStatus.PENDING.value,
                ChatStreamTurn.failure_retryable.is_(True),
                ChatStreamTurn.generation_job_id == generation_job_id,
                ChatStreamTurn.generation_attempt == generation_attempt,
                ChatStreamTurn.terminal_event_id == terminal_event_id,
            )
            .values(
                status=StreamTurnStatus.FAILED.value,
                **invalidation_values(),
                updated_at=datetime.now(timezone.utc),
            )
        )
        return bool(result.rowcount)

    @staticmethod
    async def delete_unbound(
        db: AsyncSession,
        *,
        turn_id: str,
        updated_before: datetime | None = None,
    ) -> bool:
        """미연결 턴 하나를 지우고 받은 메시지 값을 돌려준다(`_discard_unbound`)."""
        conditions = [ChatStreamTurn.id == turn_id]
        if updated_before is not None:
            conditions.append(ChatStreamTurn.updated_at <= updated_before)
        return len(await _discard_unbound(db, *conditions)) == 1

    @staticmethod
    async def owned(
        db: AsyncSession, *, turn_id: str, member_id: int, character_id: int
    ) -> ChatStreamTurn | None:
        return await db.scalar(
            select(ChatStreamTurn).where(
                ChatStreamTurn.id == turn_id,
                ChatStreamTurn.member_id == member_id,
                ChatStreamTurn.character_id == character_id,
            )
        )

    @staticmethod
    async def latest_run_id(
        db: AsyncSession, *, member_id: int, character_id: int
    ) -> str | None:
        """이 사람이 이 캐릭터와 마지막으로 쓴 chat-svc run.

        통화 종료가 판정을 받으려면 run 을 알아야 하는데, journey 의 `activeRunId` 는
        **열린 판만** 알려 준다. 10턴을 다 써서 배경 정산이 이미 닫았으면 그 값이
        비고, 그러면 정작 chat-svc 가 낸 PASS/FAIL 을 못 읽는다.

        chat-svc 정산은 멱등이라 이미 끝난 판도 저장된 결과를 그대로 돌려준다.
        그래서 닫혔든 아니든 마지막 run 을 찾아 그걸로 물어보면 된다.
        """
        return await db.scalar(
            select(ChatStreamTurn.chat_svc_run_id)
            .where(
                ChatStreamTurn.member_id == member_id,
                ChatStreamTurn.character_id == character_id,
                ChatStreamTurn.chat_svc_run_id.is_not(None),
            )
            .order_by(ChatStreamTurn.created_at.desc(), ChatStreamTurn.id.desc())
            .limit(1)
        )

    @staticmethod
    async def advance(
        db: AsyncSession,
        *,
        turn_id: str,
        event_id: int,
        generation_job_id: str | None = None,
    ) -> ChatStreamTurn:
        turn = await _get_turn(db, turn_id)
        if turn.status in _TERMINAL_STATUSES:
            return turn
        values = {
            "last_event_id": case(
                (ChatStreamTurn.last_event_id < event_id, event_id),
                else_=ChatStreamTurn.last_event_id,
            ),
            "status": case(
                (
                    ChatStreamTurn.status == StreamTurnStatus.PENDING.value,
                    StreamTurnStatus.STREAMING.value,
                ),
                else_=ChatStreamTurn.status,
            ),
            "updated_at": datetime.now(timezone.utc),
        }
        if turn.status == StreamTurnStatus.PENDING.value or (
            generation_job_id is not None and turn.generation_job_id != generation_job_id
        ):
            values.update(invalidation_values())
        if generation_job_id is not None:
            values["generation_job_id"] = generation_job_id
        await db.execute(
            update(ChatStreamTurn)
            .where(
                ChatStreamTurn.id == turn_id,
                ChatStreamTurn.status.in_(
                    (StreamTurnStatus.PENDING.value, StreamTurnStatus.STREAMING.value)
                ),
            )
            .values(values)
        )
        await db.refresh(turn)
        return turn

    @staticmethod
    async def record_accepted(
        db: AsyncSession,
        *,
        turn_id: str,
        event_id: int,
        generation_job_id: str,
        attempt: int,
        execution_mode: GenerationExecutionMode,
    ) -> ChatStreamTurn:
        if event_id < 0:
            raise ValueError("event_id must be non-negative")
        if isinstance(attempt, bool) or attempt <= 0:
            raise ValueError("attempt must be a positive integer")
        if not generation_job_id:
            raise ValueError("generation_job_id is required")
        execution_mode = GenerationExecutionMode(execution_mode)

        turn = await ChatStreamLedger.lock_terminal(db, turn_id=turn_id)
        if turn is None:
            raise LookupError(turn_id)

        current_attempt = turn.generation_attempt
        same_identity = (
            current_attempt == attempt
            and turn.generation_job_id == generation_job_id
            and turn.execution_mode == execution_mode.value
        )
        if same_identity:
            turn.last_event_id = max(turn.last_event_id, event_id)
            _touch(turn)
            await db.flush()
            return turn

        if current_attempt == 0:
            if (
                turn.status != StreamTurnStatus.PENDING
                or turn.generation_job_id is not None
                or turn.execution_mode is not None
            ):
                raise InvalidLedgerTransition("initial accepted identity conflicts")
        elif not (
            turn.status in (StreamTurnStatus.FAILED, StreamTurnStatus.PENDING)
            and turn.failure_retryable is True
            and attempt == current_attempt + 1
            and turn.committed_turn_no is None
        ):
            raise InvalidLedgerTransition("accepted cannot replace current attempt")

        turn.generation_job_id = generation_job_id
        turn.generation_attempt = attempt
        turn.execution_mode = execution_mode.value
        turn.status = StreamTurnStatus.STREAMING
        turn.last_event_id = max(turn.last_event_id, event_id)
        turn.terminal_event_id = None
        turn.failure_code = None
        turn.failure_retryable = None
        invalidate(turn)
        from app.config import get_settings
        if get_settings().chat_event_driven_recovery_enabled:
            from app.services.conversation import finalization as f
            await f.request_turn_recovery(db, turn=turn)
        _touch(turn)
        await db.flush()
        return turn

    @staticmethod
    async def bind_terminal_attempt(
        db: AsyncSession,
        *,
        turn: ChatStreamTurn,
        event_id: int,
        generation_job_id: str,
        attempt: int,
        execution_mode: GenerationExecutionMode,
        run_id: str | None,
    ) -> AttemptBindingOutcome:
        """Bind a terminal delivery to the current generation attempt."""
        if (
            run_id is not None
            and turn.chat_svc_run_id is not None
            and run_id != turn.chat_svc_run_id
        ):
            raise GenerationIdentityConflict("terminal run identity conflicts")

        if attempt < turn.generation_attempt:
            return AttemptBindingOutcome.OBSOLETE

        if turn.generation_attempt == 0 and attempt != 1:
            raise GenerationIdentityConflict("initial terminal attempt must be 1")

        if turn.generation_attempt == 0 and run_id is not None:
            turn.chat_svc_run_id = run_id

        if attempt == turn.generation_attempt:
            if (
                generation_job_id != turn.generation_job_id
                or GenerationExecutionMode(execution_mode).value != turn.execution_mode
            ):
                raise GenerationIdentityConflict(
                    "terminal generation identity conflicts"
                )
            return AttemptBindingOutcome.CURRENT

        try:
            await ChatStreamLedger.record_accepted(
                db,
                turn_id=turn.id,
                event_id=event_id,
                generation_job_id=generation_job_id,
                attempt=attempt,
                execution_mode=execution_mode,
            )
        except InvalidLedgerTransition as exc:
            raise GenerationIdentityConflict(str(exc)) from exc
        return AttemptBindingOutcome.CURRENT

    @staticmethod
    async def unfinished(db: AsyncSession) -> list[ChatStreamTurn]:
        rows = await db.scalars(
            select(ChatStreamTurn)
            .where(
                ChatStreamTurn.status.in_(
                    (StreamTurnStatus.PENDING.value, StreamTurnStatus.STREAMING.value)
                )
            )
            .order_by(ChatStreamTurn.created_at, ChatStreamTurn.id)
        )
        return list(rows)

    @staticmethod
    async def unfinished_worker(db: AsyncSession) -> list[ChatStreamTurn]:
        rows = await db.scalars(
            select(ChatStreamTurn)
            .where(
                ChatStreamTurn.execution_mode
                == GenerationExecutionMode.WORKER.value,
                ChatStreamTurn.status.in_(
                    (StreamTurnStatus.PENDING.value, StreamTurnStatus.STREAMING.value)
                ),
            )
            .order_by(ChatStreamTurn.created_at, ChatStreamTurn.id)
        )
        return list(rows)

    @staticmethod
    async def lock_terminal(db: AsyncSession, *, turn_id: str) -> ChatStreamTurn | None:
        return await db.scalar(
            select(ChatStreamTurn).where(ChatStreamTurn.id == turn_id).with_for_update()
        )

    @staticmethod
    async def mark_terminal(
        db: AsyncSession,
        *,
        turn: ChatStreamTurn,
        event_id: int,
        status: StreamTurnStatus,
        attempt: int | None = None,
    ) -> bool:
        if status not in _TERMINAL_STATUSES:
            raise ValueError("terminal status required")
        if attempt is not None and attempt != turn.generation_attempt:
            return False
        if turn.status in _TERMINAL_STATUSES:
            if turn.status != status:
                if attempt is None and event_id > turn.last_event_id:
                    turn.last_event_id = event_id
                    turn.terminal_event_id = event_id
                    _touch(turn)
                    await db.flush()
                return False
            if turn.terminal_event_id is None or event_id > turn.terminal_event_id:
                turn.last_event_id = max(turn.last_event_id, event_id)
                turn.terminal_event_id = event_id
                _touch(turn)
                await db.flush()
            return False
        turn.status = status
        turn.last_event_id = max(turn.last_event_id, event_id)
        turn.terminal_event_id = event_id
        invalidate(turn)
        _touch(turn)
        await db.flush()
        return True

    @staticmethod
    async def record_terminal_failure(
        db: AsyncSession,
        *,
        turn: ChatStreamTurn,
        event_id: int,
        attempt: int,
        code: str,
        retryable: bool,
    ) -> bool:
        if not code or not isinstance(code, str):
            raise ValueError("failure code is required")
        if not isinstance(retryable, bool):
            raise ValueError("failure retryable must be boolean")
        if attempt != turn.generation_attempt:
            return False
        if turn.status == StreamTurnStatus.COMPLETED:
            return False
        if turn.status == StreamTurnStatus.FAILED:
            if turn.failure_code != code or turn.failure_retryable is not retryable:
                raise InvalidLedgerTransition("failed terminal conflicts")
            return True

        turn.status = StreamTurnStatus.FAILED
        turn.failure_code = code
        turn.failure_retryable = retryable
        turn.last_event_id = max(turn.last_event_id, event_id)
        turn.terminal_event_id = event_id
        invalidate(turn)
        _touch(turn)
        await db.flush()
        return True
