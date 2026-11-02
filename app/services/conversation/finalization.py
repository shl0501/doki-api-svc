"""Transaction-scoped finalization operations. No commits or remote requests.

Lifecycle and ingestion lock order: pair advisory lock, call, intent, run.
A call becomes ENDED only through `close_call`.
Claims only lock a run and commit before doing any further work. Terminal writes
lock the pair, then turn and run; no path acquires pair ownership after a run lock.
"""

from __future__ import annotations

import logging
import math
import re
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.common import worker_timing as timing
from app.services.common.retry_after import RETRY_AFTER_SECONDS
from app.models.chatting.call_finalization_intent import (
    CallFinalizationIntent as Intent,
)
from app.models.chatting.chat_run_finalization import ChatRunFinalization as Run
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.chatting.video_chatting import VideoChatting, VideoChattingStatus
from app.services.character import relationship
from app.services.conversation.finalization_policy import CAP_COUNTED_CODES, retry_delay_seconds
from app.services.conversation.finalization_types import (
    AttemptOutcome,
    CallEndState,
    ClosedReason,
    FinalizationClaim,
    RunIdentity,
    StoredSettlement,
)

logger = logging.getLogger(__name__)


async def begin_write(db):
    if db.get_bind().dialect.name == "sqlite" and not db.in_transaction():
        await db.execute(text("BEGIN IMMEDIATE"))


async def database_now(db, now=None):
    if db.get_bind().dialect.name == "postgresql":
        return await db.scalar(select(func.clock_timestamp()))
    return now or datetime.now(timezone.utc)


async def lock_pair(db, member_id, character_id):
    await begin_write(db)
    if db.get_bind().dialect.name != "postgresql":
        return
    pair = (member_id, character_id)
    transaction = db.get_transaction()
    nested = db.in_nested_transaction()
    cached_transaction, pairs = db.info.get("lifecycle_pair_locks", (None, set()))
    # PostgreSQL holds the advisory lock until this outer transaction ends.
    # Savepoint rollback can release a lock acquired inside it, so never record
    # nested acquisitions. Commit/rollback must also invalidate the local proof.
    if (
        not nested and transaction is not None
        and cached_transaction is transaction and pair in pairs
    ):
        return
    await db.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
        {"key": f"{member_id}:{character_id}"},
    )
    if not nested:
        transaction = db.get_transaction()
        if cached_transaction is not transaction:
            pairs = set()
        pairs.add(pair)
        db.info["lifecycle_pair_locks"] = (transaction, pairs)


async def _call(db, call_id):
    return await db.scalar(
        select(VideoChatting)
        .where(VideoChatting.id == call_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def _intent(db, call_id):
    return await db.scalar(
        select(Intent)
        .where(Intent.call_id == call_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def _run(db, run_id):
    return await db.scalar(
        select(Run)
        .where(Run.run_id == run_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def create_call_intent(db: AsyncSession, *, call_id: int) -> None:
    call = await db.get(VideoChatting, call_id)
    if call is None:
        raise LookupError(call_id)
    await lock_pair(db, call.member_id, call.character_id)
    await _call(db, call_id)
    if await _intent(db, call_id) is None:
        db.add(Intent(call_id=call_id))
        await db.flush()


async def capture_admitted_call(db, *, member_id, character_id):
    await lock_pair(db, member_id, character_id)
    calls = list(
        await db.scalars(
            select(VideoChatting)
            .where(
                VideoChatting.member_id == member_id,
                VideoChatting.character_id == character_id,
                VideoChatting.status == VideoChattingStatus.ACTIVE,
            )
            .with_for_update()
        )
    )
    if len(calls) > 1:
        raise ValueError("CALL_IDENTITY_CONFLICT")
    if calls:
        await check_lifecycle_conflict(db, calls[0].id)
    return calls[0].id if calls else None


async def registered_run_identity(db, *, member_id, character_id, run_id):
    """Reuse immutable identity already validated at registration, never live status.

    Call usability is still read from Chat and binding still takes the lifecycle
    locks. This avoids a second full run/history GET for every admitted message.
    """
    row = await db.get(Run, run_id)
    if row is None:
        return None
    if (row.member_id, row.character_id) != (member_id, character_id):
        raise ValueError("RUN_IDENTITY_CONFLICT")
    return RunIdentity(
        row.run_id, row.member_id, row.character_id, row.stage_uid,
    )


async def register_run(db, *, identity: RunIdentity):
    if not identity.run_id or not isinstance(identity.stage_uid, uuid.UUID):
        raise ValueError("RUN_IDENTITY_INVALID")
    await lock_pair(db, identity.member_id, identity.character_id)
    row = await _run(db, identity.run_id)
    if row is None:
        db.add(
            Run(
                run_id=identity.run_id,
                member_id=identity.member_id,
                character_id=identity.character_id,
                stage_uid=identity.stage_uid,
            )
        )
        await db.flush()
        # 새 run 의 첫 등록이 이 쌍의 공략도 0점 리셋 시점이다. 첫 칩을 기다리면
        # 게이지가 옛 점수를 보이는 창이 남는다 — PASS 직후 목표 초과분과 실패 판의
        # 잔여 점수가 여기서 걷힌다.
        from app.services.character.affinity_ledger import register_run_ledger

        await register_run_ledger(
            db,
            member_id=identity.member_id,
            character_id=identity.character_id,
            run_id=identity.run_id,
        )
        return
    if (row.member_id, row.character_id, row.stage_uid) != (
        identity.member_id,
        identity.character_id,
        identity.stage_uid,
    ):
        raise ValueError("RUN_IDENTITY_CONFLICT")
    await db.flush()


async def bind_call_run(db, *, call_id, identity):
    await lock_pair(db, identity.member_id, identity.character_id)
    call = await _call(db, call_id)
    if call is None or (call.member_id, call.character_id) != (
        identity.member_id,
        identity.character_id,
    ):
        raise ValueError("CALL_IDENTITY_CONFLICT")
    from app.models.character.character_stage import CharacterStage
    stage_id = await db.scalar(select(CharacterStage.id).where(
        CharacterStage.stage_uid == identity.stage_uid,
        CharacterStage.character_id == identity.character_id,
    ))
    if call.character_stage_id is not None and call.character_stage_id != stage_id:
        raise ValueError("CALL_STAGE_CONFLICT")
    if stage_id is not None:
        call.character_stage_id = stage_id
    await create_call_intent(db, call_id=call_id)
    intent = await _intent(db, call_id)
    if intent.completed_at is not None and intent.run_id is None:
        raise ValueError("CALL_ALREADY_COMPLETED")
    if intent.run_id is not None and intent.run_id != identity.run_id:
        raise ValueError("CALL_RUN_CONFLICT")
    other = await db.scalar(
        select(Intent.call_id).where(
            Intent.run_id == identity.run_id, Intent.call_id != call_id
        )
    )
    if other is not None:
        raise ValueError("RUN_CALL_CONFLICT")
    await register_run(db, identity=identity)
    intent.run_id = identity.run_id
    await db.flush()
    if call.status == VideoChattingStatus.ENDED and intent.end_requested_at is None:
        await request_exact_run_cleanup(db, run_id=identity.run_id)
    if intent.end_reason == "ABANDONED_REENTRY":
        await request_exact_run_cleanup(db, run_id=identity.run_id)
    elif intent.end_requested_at is not None:
        await request_run(db, run_id=identity.run_id, force=True)
        await complete_requested_call(db, call_id=call_id, now=await database_now(db))


async def bind_admitted_run(db, *, turn_id, identity, dispatch_claim=None):
    await lock_pair(db, identity.member_id, identity.character_id)
    turn = await db.scalar(
        select(ChatStreamTurn).where(ChatStreamTurn.id == turn_id).with_for_update()
        .execution_options(populate_existing=True)
    )
    if turn is None:
        raise LookupError(turn_id)
    if (turn.member_id, turn.character_id) != (
        identity.member_id,
        identity.character_id,
    ) or turn.chat_svc_run_id not in (None, identity.run_id):
        raise ValueError("TURN_RUN_CONFLICT")
    first_binding = turn.chat_svc_run_id is None
    if not first_binding:
        return turn  # Immutable replay must not re-open lifecycle work.
    if (turn.status != "pending" or turn.generation_job_id is not None
        or turn.generation_attempt != 0 or turn.execution_mode is not None
        or turn.last_event_id != 0 or turn.terminal_event_id is not None):
        raise _generation_blocked()
    # This pair-serialized predispatch fence also prevents a deleted/retired
    # unbound admission from reviving when a slow session response arrives.
    await assert_generation_allowed(db, run_id=identity.run_id)
    if turn.video_chatting_id is not None:
        await assert_call_admission_allowed(
            db, member_id=identity.member_id, character_id=identity.character_id,
            call_id=turn.video_chatting_id,
        )
        await bind_call_run(db, call_id=turn.video_chatting_id, identity=identity)
    else:
        await register_run(db, identity=identity)
    turn.chat_svc_run_id = identity.run_id
    if dispatch_claim is not None:
        # Binding makes the turn visible to every sweep. Its dispatcher holds
        # it from this same commit until Chat acknowledges the attempt.
        from app.services.chat_stream.reconcile_schedule import claim_for_dispatch
        claim_for_dispatch(turn, await database_now(db), dispatch_claim)
    from app.config import get_settings
    if get_settings().chat_event_driven_recovery_enabled:
        from app.services.conversation.event_driven_recovery import schedule_turn_recovery
        await schedule_turn_recovery(db, turn.id, await database_now(db) + timedelta(seconds=timing.TURN_RECOVERY_FIRST_DUE_SECONDS))
    elif first_binding and turn.operation_kind == "message":
        await request_run(db, run_id=identity.run_id)
    await db.flush()
    return turn


async def request_exact_run_cleanup(db, *, run_id):
    """Persist a pinned exit while the caller holds the lifecycle pair lock."""
    row = await _run(db, run_id)
    if row is None:
        raise ValueError("RUN_NOT_REGISTERED")
    if row.state == "succeeded" or row.close_without_settlement:
        return
    row.close_without_settlement = True
    row.request_version += 1
    if row.state != "running":
        row.state = "pending"
        row.available_at = await database_now(db)
    row.updated_at = await database_now(db)
    await db.flush()


async def request_run(db, *, run_id, force=False, turn_no=None):
    row = await _run(db, run_id)
    if row is None:
        raise ValueError("RUN_NOT_REGISTERED")
    if row.state == "succeeded" or row.close_without_settlement:
        return
    promoted = force and not row.force_finalize
    new_turn = turn_no is not None and (
        row.requested_turn_no is None or turn_no > row.requested_turn_no
    )
    # A terminal with no turn number is still one new accepted check.
    new_check = not force and (turn_no is None or new_turn)
    if promoted or new_check:
        row.request_version += 1
        row.force_finalize = row.force_finalize or force
        if new_turn:
            row.requested_turn_no = turn_no
        if row.state == "idle" or (
            row.state == "pending"
            and row.last_error_code in (None, "GENERATION_PENDING")
        ):
            row.state = "pending"
            row.available_at = await database_now(db)
        row.updated_at = await database_now(db)
    await db.flush()


async def request_turn_recovery(db, *, turn):
    from app.config import get_settings
    if get_settings().chat_event_driven_recovery_enabled:
        from app.services.conversation.event_driven_recovery import schedule_turn_recovery
        await schedule_turn_recovery(db, turn.id, await database_now(db) + timedelta(seconds=timing.TURN_RECOVERY_FIRST_DUE_SECONDS))
    else:
        await request_run(db, run_id=turn.chat_svc_run_id)


async def request_terminal_check(db, *, turn, turn_no):
    from app.config import get_settings
    if get_settings().chat_event_driven_recovery_enabled:
        return  # RUN_STATE triggers lifecycle work; terminal receipts are final.
    if turn.operation_kind != "message" or not turn.chat_svc_run_id:
        return
    # Unbound historical turns cannot safely manufacture run context.
    row = await _run(db, turn.chat_svc_run_id)
    if row is None:
        return
    if (row.member_id, row.character_id) != (turn.member_id, turn.character_id):
        raise ValueError("TURN_RUN_CONFLICT")
    await request_run(db, run_id=row.run_id, turn_no=turn_no)


async def check_lifecycle_conflict(db, call_id):
    intent = await _intent(db, call_id)
    if (
        intent is not None
        and intent.end_requested_at is not None
        and intent.completed_at is None
    ):
        raise HTTPException(
            409,
            detail={"code": "CALL_FINALIZATION_IN_PROGRESS"},
            headers={"Retry-After": RETRY_AFTER_SECONDS},
        )
    return intent


async def request_call_end(db, *, member_id, call_id, now):
    await begin_write(db)
    call = await db.get(VideoChatting, call_id)
    if call is None or call.member_id != member_id:
        raise HTTPException(404, detail="통화를 찾을 수 없습니다.")
    await lock_pair(db, member_id, call.character_id)
    call = await _call(db, call_id)
    intent = await _intent(db, call_id)
    if call.status == VideoChattingStatus.ENDED:
        return await read_call_state(db, call_id=call_id)
    if intent is None:
        await create_call_intent(db, call_id=call_id)
        intent = await _intent(db, call_id)
    if intent.end_requested_at is None:
        intent.end_requested_at = now
        intent.end_reason = "USER_END"
    await retire_closed_unbound(db, member_id=member_id, character_id=call.character_id)
    if intent.run_id is None:
        if intent.session_requested_at is None:
            legacy_run = await has_legacy_run_evidence(db, call_id=call_id)
            if legacy_run:
                intent.session_last_error_code = "LEGACY_SESSION_RECOVERY_REQUIRED"
                await db.flush()
                return await read_call_state(db, call_id=call_id)
            return await _mark_call_completed(db, call=call, intent=intent, now=now)
        await db.flush()
        return await read_call_state(db, call_id=call_id)
    run = await _run(db, intent.run_id)
    if run.close_without_settlement and run.state != "succeeded":
        # An already retired finite ABANDONED run still cannot fabricate a
        # verdict. The runner must validate a pinned FREE_CHAT close instead.
        if run.state == "idle":
            run.state = "pending"
            run.available_at = await database_now(db)
            run.request_version += 1
    if intent.run_id:
        if _verified_unjudged_lifecycle_close(run):
            await complete_unjudged_call(db, call_id=call_id, now=now)
            return await read_call_state(db, call_id=call_id)
        await request_run(db, run_id=intent.run_id, force=True)
    await db.flush()
    return await complete_requested_call(db, call_id=call_id, now=now)


async def read_call_state(db, *, call_id):
    intent = await db.get(Intent, call_id)
    call = await db.get(VideoChatting, call_id)
    row = await db.get(Run, intent.run_id) if intent and intent.run_id else None
    return CallEndState(
        call_id,
        intent.run_id if intent else None,
        bool((intent and intent.completed_at) or (call and call.status == VideoChattingStatus.ENDED)),
        StoredSettlement.from_json(row.settlement) if row and row.settlement else None,
        "CALL_RUN_CLOSED" if row and row.last_error_code == "RUN_GONE" else None,
    )


async def complete_requested_call(db, *, call_id, now):
    call = await db.get(VideoChatting, call_id)
    if call is None:
        raise LookupError(call_id)
    await lock_pair(db, call.member_id, call.character_id)
    call = await _call(db, call_id)
    intent = await _intent(db, call_id)
    if (
        intent is None
        or intent.completed_at
        or intent.end_requested_at is None
        or intent.run_id is None
    ):
        return await read_call_state(db, call_id=call_id)
    run = await _run(db, intent.run_id)
    if run.state != "succeeded" or run.settlement is None:
        return await read_call_state(db, call_id=call_id)
    cached = StoredSettlement.from_json(run.settlement)
    call.mission_cleared = cached.passed
    return await _mark_call_completed(db, call=call, intent=intent, now=now)


async def close_call(db, *, call, now):
    """End the call and leave its one `call_end` marker. Every ENDED write goes through here.

    The caller holds the pair and call locks. Repeating it changes nothing; an
    earlier marker keeps its time. Without a room the call still ends, unmarked.
    Money and intent fields stay with the caller.
    """
    call.status = VideoChattingStatus.ENDED
    marker = await db.scalar(
        select(ChattingHistory)
        .where(
            ChattingHistory.video_chatting_id == call.id,
            ChattingHistory.message_type == "call_end",
        )
        .order_by(ChattingHistory.id)
        .limit(1)
    )
    call.ended_at = call.ended_at or (marker.occurred_at if marker else None) or now
    if marker is None:
        room = await db.scalar(
            select(ChattingRoom).where(
                ChattingRoom.member_id == call.member_id,
                ChattingRoom.character_id == call.character_id,
            )
        )
        if room is not None:
            marker = ChattingHistory(
                chatting_room_id=room.id,
                video_chatting_id=call.id,
                sender_type="system",
                message_type="call_end",
                occurred_at=call.ended_at,
            )
            db.add(marker)
    await db.flush()
    return marker


async def _mark_call_completed(db, *, call, intent, now):
    call_id = call.id
    marker = await close_call(db, call=call, now=now)
    intent.call_end_history_id = marker.id if marker else None
    intent.completed_at = now
    await db.flush()
    return await read_call_state(db, call_id=call_id)


def due_run_condition(now, *, kind=None):
    """The rows `claim_due` may take, so a candidate read cannot drift from it.

    `end` is a run whose exit was requested and `check` is ordinary progression.
    They live in one table and one due order, which is why a selection policy has
    to name them apart rather than trust arrival order to keep them fair.
    """
    condition = and_(
        Run.lifecycle_dispatched_at.is_(None),
        or_(
            and_(Run.state == "pending", Run.available_at <= now),
            and_(Run.state == "running", Run.lease_until <= now),
        ),
    )
    if kind is None:
        return condition
    if kind not in ("end", "check"):
        raise ValueError("unknown finalization due kind")
    terminal = or_(Run.force_finalize.is_(True), Run.close_without_settlement.is_(True))
    return and_(condition, terminal if kind == "end" else ~terminal)


async def claim_due(db, *, now, lease_seconds, run_id=None, kind=None):
    await begin_write(db)
    now = await database_now(db, now)
    statement = select(Run).where(due_run_condition(now, kind=kind))
    if run_id is not None:
        statement = statement.where(Run.run_id == run_id)
    row = await db.scalar(
        statement.order_by(Run.available_at, Run.run_id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if row is None:
        return None
    row.state = "running"
    row.attempt_count += 1
    row.lease_token = uuid.uuid4()
    row.lease_until = now + timedelta(seconds=lease_seconds)
    row.claimed_version = row.request_version
    row.updated_at = now
    await db.flush()
    return FinalizationClaim(
        RunIdentity(
            row.run_id,
            row.member_id,
            row.character_id,
            row.stage_uid,
        ),
        row.lease_token,
        row.claimed_version,
        row.force_finalize,
        row.requested_turn_no,
        row.attempt_count,
        row.close_without_settlement,
        row.failure_count,
        row.lifecycle_operation_id,
    )


def _utc(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


async def _fenced(db, claim, now):
    row = await _run(db, claim.identity.run_id)
    now = await database_now(db, now)
    if (
        row is None
        or row.state != "running"
        or row.lease_token != claim.lease_token
        or row.claimed_version != claim.claimed_version
        or row.attempt_count != claim.attempt_count
        or _utc(row.lease_until) <= now
    ):
        return None, now
    return row, now


def _release(row, now):
    row.lease_token = None
    row.lease_until = None
    row.claimed_version = None
    row.updated_at = now


async def finish_check(db, *, claim, now):
    row, now = await _fenced(db, claim, now)
    if row is None:
        return AttemptOutcome.LEASE_LOST
    row.state = (
        "pending"
        if row.request_version != claim.claimed_version
        or row.force_finalize
        or row.close_without_settlement
        else "idle"
    )
    row.available_at = now
    row.failure_count = 0
    _reset_failure_cap(row)
    row.last_error_code = None
    _release(row, now)
    await db.flush()
    return AttemptOutcome.NOT_EXHAUSTED


async def record_retry(db, *, claim, error_code, now, next_due=None):
    row, now = await _fenced(db, claim, now)
    if row is None:
        return AttemptOutcome.LEASE_LOST
    row.state = "pending"
    code = re.sub("[^A-Z0-9_]", "_", error_code.upper())[:64]
    normal_wait = code == "GENERATION_PENDING"
    if not normal_wait:
        row.failure_count += 1
        if _failure_cap_reached(row, code, now):
            # 재시도를 멈추고 정산 없는 종료로 넘긴다. 상태 값은 그대로 두고 정산 워커의
            # 기존 종료 경로(close_without_settlement)가 이 행을 다시 가져간다.
            row.close_without_settlement = True
            row.closed_reason = ClosedReason.FAILURE_CAP.value
            row.available_at = now
            row.last_error_code = code
            _release(row, now)
            await db.flush()
            logger.error(
                "finalization.closed_by_cap run_id=%s cap_failure_count=%s failure_count=%s first_failed_at=%s code=%s",
                row.run_id, row.cap_failure_count, row.failure_count,
                row.first_failed_at.isoformat(), code,
            )
            return AttemptOutcome.CLOSED_BY_CAP
    delay = retry_delay_seconds(error_code=code, failure_count=row.failure_count)
    if normal_wait and row.request_version != claim.claimed_version:
        delay = 0
    row.available_at = now + timedelta(seconds=delay)
    if normal_wait and next_due is not None and row.request_version == claim.claimed_version:
        row.available_at = max(row.available_at, _utc(next_due))
    row.last_error_code = code
    _release(row, now)
    await db.flush()
    return AttemptOutcome.DEFERRED if normal_wait else AttemptOutcome.RETRY


def _reset_failure_cap(row):
    """성공·진행 확인 뒤에 상한 계수를 처음으로 돌린다."""
    row.cap_failure_count = 0
    row.first_failed_at = None


def _failure_cap_reached(row, code, now):
    """상한이 켜져 있고 계수 대상 코드(`CAP_COUNTED_CODES`)면 세고, 상한에 닿았는지 답한다.

    전송 실패 코드는 세지도 판정하지도 않는다. 기간도 첫 계수 실패부터 재고, 계수 대상
    실패가 다시 났을 때만 판정한다 — chat-svc 장애가 길어져도 그것만으로는 닫히지 않는다.

    이미 까닭을 남기고 닫는 중인 행은 다시 세지 않는다. 그 행이 계속 실패하면 보통의
    백오프로 돌며, 같은 행이 매번 즉시 다시 잡히는 일은 없다. 사용자 이탈로 이미 닫는 중이던
    행(까닭 없음)은 상한에 닿으면 까닭을 얻어, 명시적 종료가 남은 통화도 마무리된다.
    """
    from app.config import get_settings

    settings = get_settings()
    if not settings.finalization_failure_cap_enabled or row.closed_reason is not None:
        return False
    if code not in CAP_COUNTED_CODES:
        return False
    row.cap_failure_count = (row.cap_failure_count or 0) + 1
    if row.first_failed_at is None:
        row.first_failed_at = now
    elapsed = (now - _utc(row.first_failed_at)).total_seconds()
    return (
        row.cap_failure_count >= settings.finalization_failure_cap
        or elapsed >= settings.finalization_failure_window_seconds
    )


async def mark_unjudged_close(db, *, claim, reason, now):
    """잡고 있는 정산 시도를 정산 없는 종료로 바꾼다. 다음 순회가 기존 종료 경로를 탄다."""
    row, now = await _fenced(db, claim, now)
    if row is None:
        return AttemptOutcome.LEASE_LOST
    row.state = "pending"
    row.close_without_settlement = True
    row.closed_reason = row.closed_reason or ClosedReason(reason).value
    row.available_at = now
    row.last_error_code = None
    _release(row, now)
    await db.flush()
    return AttemptOutcome.BLOCKED_CLOSE


async def request_unjudged_close(db, *, run_id, reason):
    """운영 명령의 정산 없는 종료. 호출자가 쌍 잠금을 잡고 있다.

    `request_exact_run_cleanup` 과 같지만 까닭을 남긴다. 까닭이 있으면 명시적 종료를
    기다리는 통화도 판정 없이 마무리되고, 이미 끝난 통화의 원장도 다시 닫힌다.
    돌려주는 값은 행을 바꿨는지다.
    """
    row = await _run(db, run_id)
    if row is None:
        raise ValueError("RUN_NOT_REGISTERED")
    if row.state == "succeeded" or (row.close_without_settlement and row.closed_reason):
        return False
    now = await database_now(db)
    row.close_without_settlement = True
    row.closed_reason = ClosedReason(reason).value
    row.request_version += 1
    if row.state != "running":
        row.state = "pending"
        row.available_at = now
    row.updated_at = now
    await db.flush()
    return True


RUN_GONE_ATTEMPTS = 3
RUN_GONE_MIN_SECONDS = 120.0
_RUN_GONE_CODE = re.compile(r"^RUN_GONE_(\d+)_(\d+)$")


async def clear_run_gone_streak(db, *, claim, now):
    """A validated snapshot breaks consecutive absence, even if later I/O fails."""
    row, now = await _fenced(db, claim, now)
    if row is not None and _RUN_GONE_CODE.fullmatch(row.last_error_code or ""):
        row.last_error_code = None
        row.updated_at = now
        await db.flush()


async def record_run_gone(db, *, claim, now):
    """Record an authoritative RUN_NOT_FOUND; retire only after sustained absence.

    Keep the run, call and accepted end intent for audit. A missing run cannot
    produce a settlement, so close the call without completing that intent.
    """
    await lock_pair(db, claim.identity.member_id, claim.identity.character_id)
    call_id = await db.scalar(
        select(Intent.call_id).where(Intent.run_id == claim.identity.run_id)
    )
    call = None
    if call_id is not None:
        call = await _call(db, call_id)
        await _intent(db, call_id)
    row, now = await _fenced(db, claim, now)
    if row is None:
        return AttemptOutcome.LEASE_LOST
    # Use the fenced row and database clock, not an old claim or a worker clock.
    # Round up so fractional seconds cannot shorten the observation floor.
    count, first_seen = 1, math.ceil(now.timestamp())
    match = _RUN_GONE_CODE.fullmatch(row.last_error_code or "")
    if match:
        count, first_seen = int(match[1]) + 1, int(match[2])
    if (
        count < RUN_GONE_ATTEMPTS
        or now.timestamp() - first_seen < RUN_GONE_MIN_SECONDS
    ):
        return await record_retry(
            db, claim=claim, now=now, error_code=f"RUN_GONE_{count}_{first_seen}"
        )
    row.state = "idle"
    row.close_without_settlement = True
    row.last_error_code = "RUN_GONE"
    if call is not None and call.status == VideoChattingStatus.ACTIVE:
        await close_call(db, call=call, now=now)
    _release(row, now)
    await db.flush()
    return AttemptOutcome.RUN_GONE


async def ingest_settlement(db, *, claim, remote, now):
    identity = claim.identity
    await lock_pair(db, identity.member_id, identity.character_id)
    call_id = await db.scalar(
        select(Intent.call_id).where(Intent.run_id == identity.run_id)
    )
    if call_id is not None:
        await _call(db, call_id)
        await _intent(db, call_id)
    row, now = await _fenced(db, claim, now)
    if row is None:
        return AttemptOutcome.LEASE_LOST
    if (row.member_id, row.character_id, row.stage_uid, row.run_id) != (
        identity.member_id,
        identity.character_id,
        remote.stage_uid,
        remote.run_id,
    ) or type(remote.passed) is not bool:
        raise ValueError("SETTLEMENT_IDENTITY_INVALID")
    # 정산은 chapter COMPLETED 에서만 만들어진다 — 그 자체가 종료 확인이다.
    from app.services.conversation.run_state_projection import ConfirmedClosure, confirm_closure
    await confirm_closure(db, row.run_id, ConfirmedClosure("COMPLETED"))
    next_due = await _unfinished_reference_due(db, row.run_id, confirmed_closed=True)
    if next_due is not None:
        return await record_retry(db, claim=claim, error_code="GENERATION_PENDING", now=now, next_due=next_due)
    await relationship.apply_settlement(
        db,
        member_id=row.member_id,
        character_id=row.character_id,
        run_id=row.run_id,
        stage_uid=row.stage_uid,
        passed=remote.passed,
        affinity_score=remote.affinity_score,
        affinity_target=remote.affinity_target,
    )
    stage = await relationship.get_stage(
        db, member_id=row.member_id, character_id=row.character_id
    )
    row.settlement = StoredSettlement(
        run_id=row.run_id,
        stage_uid=row.stage_uid,
        passed=remote.passed,
        affinity_score=remote.affinity_score,
        affinity_target=remote.affinity_target,
        reason_codes=tuple(remote.reason_codes),
        final_dialogue=remote.dialogue,
        applied_stage=stage,
    ).to_json()
    row.state = "succeeded"
    row.completed_at = now
    row.failure_count = 0
    _reset_failure_cap(row)
    row.last_error_code = None
    _release(row, now)
    await db.flush()
    if call_id is not None:
        await complete_requested_call(db, call_id=call_id, now=now)
    return AttemptOutcome.SUCCEEDED


async def finish_abandoned(db, *, claim, now, free_chat=False, closure=None):
    """`closure` 는 호출자가 chat-svc 에서 확인한 종료다(있으면 투영에 먼저 옮긴다)."""
    # Pair first: end admission and an unjudged close must not both win.
    await lock_pair(db, claim.identity.member_id, claim.identity.character_id)
    intent = await db.scalar(
        select(Intent).where(Intent.run_id == claim.identity.run_id)
    )
    call = None
    if intent is not None:
        call = await _call(db, intent.call_id)
        intent = await _intent(db, intent.call_id)
    row, now = await _fenced(db, claim, now)
    if row is None:
        return AttemptOutcome.LEASE_LOST
    if closure is not None:
        from app.services.conversation.run_state_projection import confirm_closure
        await confirm_closure(db, row.run_id, closure)
    next_due = await _unfinished_reference_due(db, row.run_id, confirmed_closed=closure is not None)
    if next_due is not None:
        return await record_retry(db, claim=claim, error_code="GENERATION_PENDING", now=now, next_due=next_due)
    # 까닭이 남은 종료(상한·평가 불가·운영 명령)는 통화까지 판정 없이 마무리한다. 까닭이
    # 없는 예전 종료는 아래의 기존 분기를 그대로 탄다.
    reasoned = row.closed_reason is not None
    if intent is not None and intent.end_reason == "ABANDONED_REENTRY":
        if intent.session_requested_at is not None:
            intent.completed_at = now
    elif intent is not None and intent.end_requested_at is not None:
        if free_chat and intent.end_reason == "USER_END":
            row.state = "succeeded"
            row.close_without_settlement = True
            row.completed_at = now
            row.failure_count = 0
            row.last_error_code = None
            _release(row, now)
            await db.flush()
            await complete_unjudged_call(
                db, call_id=intent.call_id, now=now, free_chat=True
            )
            return AttemptOutcome.SUCCEEDED
        if reasoned:
            # 사용자가 끝내기를 눌렀지만 판정이 나올 수 없다. 결과 없이 통화를 마무리해
            # /end 대기가 끝나게 한다. 판정이 없으므로 mission_cleared 는 비워 둔다.
            row.state = "succeeded"
            row.close_without_settlement = True
            row.completed_at = now
            row.failure_count = 0
            _reset_failure_cap(row)
            row.last_error_code = None
            _release(row, now)
            await db.flush()
            if intent.completed_at is None:
                await _mark_call_completed(db, call=call, intent=intent, now=now)
            return AttemptOutcome.SUCCEEDED
        return await record_retry(
            db, claim=claim, error_code="ABANDONED_AFTER_EXPLICIT_END", now=now
        )
    elif reasoned and call is not None and call.status == VideoChattingStatus.ACTIVE:
        # abandon_call 과 같은 처리다. 통화를 닫고 다음 진입이 같은 판을 잇지 않게 한다.
        # 과금 칸(billed_minutes·billed_until)은 건드리지 않는다.
        await close_call(db, call=call, now=now)
        intent.end_reason = "ABANDONED_REENTRY"
        if intent.session_requested_at is not None:
            intent.completed_at = now
    row.state = "idle"
    row.close_without_settlement = True
    _reset_failure_cap(row)
    row.last_error_code = "RUN_CLOSED_WITHOUT_SETTLEMENT"
    _release(row, now)
    await db.flush()
    return AttemptOutcome.NOT_EXHAUSTED


def _generation_blocked():
    return HTTPException(409, detail={"code": "CALL_FINALIZATION_IN_PROGRESS"}, headers={"Retry-After": RETRY_AFTER_SECONDS})


async def assert_generation_allowed(db, *, run_id):
    row = await db.scalar(select(Run).where(Run.run_id == run_id).execution_options(populate_existing=True))
    if row is not None and (row.close_without_settlement or row.force_finalize or row.state == "succeeded"):
        raise _generation_blocked()
    return row


async def assert_call_admission_allowed(db, *, member_id, character_id, call_id):
    """Caller holds the pair lock; admission and first binding share this fence."""
    call = await _call(db, call_id)
    if call is None or (call.member_id, call.character_id) != (member_id, character_id):
        raise ValueError("CALL_IDENTITY_CONFLICT")
    intent = await _intent(db, call_id)
    if call.status != VideoChattingStatus.ACTIVE or (intent and (intent.end_requested_at is not None or intent.completed_at is not None)):
        raise _generation_blocked()
    if intent is not None and intent.run_id is not None:
        await assert_generation_allowed(db, run_id=intent.run_id)


async def retire_closed_unbound(db, *, member_id, character_id):
    """Retire only API admissions that cannot have dispatched a generation.

    The pair lock and bind_admitted_run's current-state/lifecycle checks fence
    slow prebind callers. The status is an API tombstone, not a Chat terminal.
    """
    from app.services.chat_stream.reconcile_schedule import invalidation_values

    closed_calls = select(VideoChatting.id).outerjoin(Intent, Intent.call_id == VideoChatting.id).outerjoin(Run, Run.run_id == Intent.run_id).where(
        VideoChatting.member_id == member_id, VideoChatting.character_id == character_id,
        or_(VideoChatting.status == VideoChattingStatus.ENDED, Intent.end_requested_at.is_not(None), Intent.completed_at.is_not(None),
            Run.force_finalize.is_(True), Run.close_without_settlement.is_(True), Run.state == "succeeded"),
    )
    await db.execute(update(ChatStreamTurn).where(
        ChatStreamTurn.member_id == member_id, ChatStreamTurn.character_id == character_id,
        ChatStreamTurn.video_chatting_id.in_(closed_calls), ChatStreamTurn.status == "pending",
        ChatStreamTurn.chat_svc_run_id.is_(None), ChatStreamTurn.generation_job_id.is_(None),
        ChatStreamTurn.generation_attempt == 0, ChatStreamTurn.execution_mode.is_(None), ChatStreamTurn.last_event_id == 0,
        ChatStreamTurn.terminal_event_id.is_(None),
    ).values(status="failed", failure_code="CALL_CLOSED_BEFORE_BIND", failure_retryable=False,
             **invalidation_values()).execution_options(synchronize_session=False))


async def begin_closed_reconciliation(db, *, claim, now, judged):
    """Persist a generation barrier before reading remote terminal references."""
    await lock_pair(db, claim.identity.member_id, claim.identity.character_id)
    row, now = await _fenced(db, claim, now)
    if row is None:
        return False
    if judged:
        row.force_finalize = True
    elif not row.force_finalize:
        # An accepted explicit finite end remains a settlement request even if
        # Chat reports ABANDONED. Its existing force flag already fences writes.
        row.close_without_settlement = True
    await db.flush()
    await retire_closed_unbound(db, member_id=row.member_id, character_id=row.character_id)
    return True


async def _unfinished_reference_due(db, run_id, *, required_turn_no=None, confirmed_closed=False):
    calls = select(Intent.call_id).where(Intent.run_id == run_id)
    due = await db.scalar(select(func.min(ChatStreamTurn.reconcile_available_at)).where(
        ChatStreamTurn.status.in_(("pending", "streaming")),
        or_(ChatStreamTurn.chat_svc_run_id == run_id,
            and_(ChatStreamTurn.chat_svc_run_id.is_(None), ChatStreamTurn.video_chatting_id.in_(calls))),
    ))
    if due is not None:
        from app.services.conversation.completion_diagnostics import record_readiness
        record_readiness("unfinished_reference")
        return due
    from app.services.conversation.run_state_projection import completion_projection_due
    return await completion_projection_due(
        db, run_id, required_turn_no=required_turn_no, confirmed_closed=confirmed_closed
    )


async def wake_ready_completion(db, *, run_id):
    """Advance an existing retry only after committed prerequisites are ready.

    Receipt callers already hold the lifecycle pair/run locks. Do not create a
    new request, replace an active lease, or change the accepted completion.

    Returns whether a committed completion for this run is now ready, so the
    caller can notify the fixed consumers for that run only. Readiness, not a
    changed `available_at`, is the signal: an item that was already due may have
    lost its earlier notification, and a lost notification must still recover.
    """
    row = await _run(db, run_id)
    if row is None or row.state != "pending" or row.last_error_code != "GENERATION_PENDING":
        return False
    if await _unfinished_reference_due(db, run_id) is not None:
        return False
    now = await database_now(db)
    if _utc(row.available_at) > now:
        row.available_at = now
        row.updated_at = now
        await db.flush()
    # Recorded on the session so a caller that commits later can notify without
    # reopening a transaction or guessing which runs became ready.
    db.info.setdefault("completion_ready_runs", set()).add(run_id)
    return True


def ready_completions(db):
    """Runs this session proved ready; cleared so one commit notifies once."""
    ready = db.info.pop("completion_ready_runs", None)
    return frozenset(ready or ())


async def request_closed_reference_cleanup(db, *, run_id):
    """Repair old completed jobs with unfinished references, retaining settlement.

    Current writers cannot bind across the closure barrier. This also repairs
    rows left by a pre-barrier writer when their blocked retry is observed.
    """
    identity = await db.get(Run, run_id)
    if identity is None:
        return False
    await lock_pair(db, identity.member_id, identity.character_id)
    row = await _run(db, run_id)
    next_due = await _unfinished_reference_due(db, run_id)
    if row.state != "succeeded" or next_due is None:
        return False
    row.state = "pending"
    if row.settlement is not None:
        row.force_finalize = True
    else:
        row.close_without_settlement = True
    row.request_version += 1
    row.available_at = await database_now(db)
    await db.flush()
    return True


async def pending_barrier_run_id(db, *, member_id, character_id):
    """Only current-call progress checks may be bypassed before a finite run GET.

    Unknown/unbound and prior-run jobs remain barriers. Exhaustion discovered by
    the finite GET is promoted to force_finalize before waiting.
    """
    current = select(Intent.run_id).join(VideoChatting, VideoChatting.id == Intent.call_id).where(
        VideoChatting.member_id == member_id,
        VideoChatting.character_id == character_id,
        VideoChatting.status == VideoChattingStatus.ACTIVE,
        Intent.end_requested_at.is_(None),
        Intent.run_id.is_not(None),
    )
    return await db.scalar(select(Run.run_id).where(
        Run.member_id == member_id, Run.character_id == character_id,
        Run.state.in_(["pending", "running"]),
        or_(Run.force_finalize.is_(True), Run.close_without_settlement.is_(True), Run.run_id.not_in(current)),
    ).order_by(Run.created_at).limit(1))


def _verified_unjudged_lifecycle_close(run):
    return bool(
        run is not None
        and run.lifecycle_operation_id is not None
        and run.lifecycle_command_kind == "CLOSE_WITHOUT_SETTLEMENT"
        and run.lifecycle_result_digest is not None
        and run.lifecycle_applied_at is not None
        and run.state == "succeeded"
        and run.close_without_settlement
        and run.completed_at is not None
        and run.settlement is None
    )


async def complete_unjudged_call(db, *, call_id, now, free_chat=False):
    """Complete a runner-confirmed FREE close or an applied canonical lifecycle close."""
    call = await db.get(VideoChatting, call_id)
    if call is None:
        raise LookupError(call_id)
    await lock_pair(db, call.member_id, call.character_id)
    call = await _call(db, call_id)
    intent = await _intent(db, call_id)
    if intent is None or intent.end_reason != "USER_END" or intent.end_requested_at is None or intent.run_id is None:
        return await read_call_state(db, call_id=call_id)
    run = await _run(db, intent.run_id)
    if not free_chat and not _verified_unjudged_lifecycle_close(run):
        return await read_call_state(db, call_id=call_id)
    if (
        run.state != "succeeded"
        or not run.close_without_settlement
        or run.completed_at is None
        or run.settlement is not None
    ):
        return await read_call_state(db, call_id=call_id)
    return await _mark_call_completed(db, call=call, intent=intent, now=now)


async def has_legacy_run_evidence(db, *, call_id):
    remote_turn = await db.scalar(select(ChatStreamTurn.id).where(
        ChatStreamTurn.video_chatting_id == call_id, ChatStreamTurn.chat_svc_run_id.is_not(None),
    ).limit(1))
    if remote_turn is not None:
        return True
    return await db.scalar(select(ChattingHistory.id).where(
        ChattingHistory.video_chatting_id == call_id,
        ChattingHistory.sender_type.in_(["user", "character"]),
    ).limit(1)) is not None


async def pending_session_cleanup_call_id(db, *, member_id, character_id):
    return await db.scalar(select(Intent.call_id).join(VideoChatting, VideoChatting.id == Intent.call_id).where(
        VideoChatting.member_id == member_id, VideoChatting.character_id == character_id,
        VideoChatting.status == VideoChattingStatus.ENDED, Intent.run_id.is_(None),
        Intent.session_requested_at.is_not(None), Intent.completed_at.is_(None),
    ).order_by(Intent.call_id).limit(1))
