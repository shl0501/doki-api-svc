"""Finite delivery and fenced application of Chat-owned lifecycle results."""

from __future__ import annotations

from app.services.character.chat_svc_http import ChatSvcClients
import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from enum import Enum

from sqlalchemy import and_, or_, select

from app.services.common import worker_timing as timing
from app.config import get_settings
from app.models.character.character import Character
from app.models.chatting.call_finalization_intent import (
    CallFinalizationIntent as Intent,
)
from app.models.chatting.chat_run_finalization import ChatRunFinalization as Run
from app.models.chatting.video_chatting import VideoChattingStatus
from app.services.character import chat_svc_lifecycle as transport
from app.services.character.chat_svc import Settlement
from app.services.conversation import finalization as f
from app.services.conversation.finalization_types import (
    AttemptOutcome,
    FinalizationClaim,
    RunIdentity,
)
from app.services.conversation.lifecycle_types import LifecyclePurpose

from app.services.conversation import completion_phase_diagnostics as phase_metrics
from app.services.common import command_stages
from app.services.common.db_work_budget import adopt_role

logger = logging.getLogger(__name__)


class _CompletionNotDue(RuntimeError):
    def __init__(self, purpose):
        super().__init__("completion is not locally due")
        self.purpose = purpose


class CompletionProgress(Enum):
    """Why one completion attempt ended, so only real progress drains again.

    A duplicate of an already applied result may still refresh an ACK token, but
    it moves no settlement forward. Treating it as work made the consumer spin.
    """

    ADVANCED = "advanced"
    DEFERRED = "deferred"
    DUPLICATE = "duplicate"
    NO_WORK = "no_work"

    def __bool__(self):
        return self is CompletionProgress.ADVANCED


@dataclass(frozen=True, slots=True)
class ClaimedCompletion:
    claim: FinalizationClaim
    event: transport.Completion


# One consumer applies one completion at a time, so claiming more only risks
# expiring the leases of the ones still queued behind it.
LOCAL_COMPLETION_CLAIMS = 1


@dataclass(slots=True)
class _CompletionAttempt:
    purpose: LifecyclePurpose | None = None
    outcome: str = "ignored"
    reason: str | None = "completion_not_owned"


async def prepare_command(db, *, claim, command_kind, now):
    row, now = await f._fenced(db, claim, now)
    if row is None:
        return None
    if row.lifecycle_request is not None:
        return dict(row.lifecycle_request)
    if row.lifecycle_operation_id is not None:
        return None  # An applied request has been compacted, never recreated.
    character_uid = await db.scalar(
        select(Character.character_uid).where(Character.id == row.character_id)
    )
    if character_uid is None:
        raise ValueError("LIFECYCLE_CHARACTER_UNAVAILABLE")
    operation_id = uuid.uuid5(uuid.NAMESPACE_URL, "api-svc:lifecycle:" + row.run_id).hex
    request = {
        "operationId": operation_id,
        "clientActionId": operation_id,
        "commandKind": command_kind,
        "characterUid": str(character_uid),
        "chapterUid": str(row.stage_uid),
    }
    row.lifecycle_operation_id = operation_id
    row.lifecycle_command_kind = command_kind
    row.lifecycle_request = request
    row.updated_at = now
    await db.flush()
    return dict(request)


async def mark_dispatched(db, *, claim, operation_id, now):
    row, now = await f._fenced(db, claim, now)
    if row is None or row.lifecycle_operation_id != operation_id:
        return False
    row.lifecycle_dispatched_at = now
    row.state = "pending"
    row.failure_count = 0
    f._reset_failure_cap(row)
    row.last_error_code = None
    f._release(row, now)
    await db.flush()
    return True


async def receive_completion(db, *, event, now):
    """Store immutable proof without taking or extending an applier's lease."""
    await f.begin_write(db)
    row = await f._run(db, event.runId)
    if row is None or (row.lifecycle_operation_id, str(row.member_id), row.stage_uid,
                       row.lifecycle_command_kind) != (
        event.operationId, event.userId, event.chapterUid, event.commandKind
    ):
        return False
    character_uid = await db.scalar(select(Character.character_uid).where(Character.id == row.character_id))
    if character_uid != event.characterUid:
        return False
    if row.lifecycle_result_digest is not None:
        if row.lifecycle_result_digest != event.resultDigest or row.lifecycle_applied_at is None:
            return False
        row.lifecycle_ack_pending_token = event.claimToken
        row.lifecycle_acknowledged_at = None
        await db.flush()
        return True
    previous = row.lifecycle_completion_payload
    if previous is not None and previous['resultDigest'] != event.resultDigest:
        return False
    now = await f.database_now(db, now)
    payload = event.model_dump(mode='json')
    # A legacy redelivery must not discard a previously validated terminal fact.
    if previous is not None and payload.get('runState') is None:
        payload['runState'] = previous.get('runState')
    row.lifecycle_completion_payload = payload
    row.lifecycle_received_at = row.lifecycle_received_at or now
    if row.lifecycle_dispatched_at is None:
        # Completion itself proves acceptance and fences an in-flight sender.
        row.lifecycle_dispatched_at = now
        row.state = 'pending'
        row.available_at = now
        f._release(row, now)
    await db.flush()
    return True


async def pending_completions(db, *, now, limit=timing.LOOP_BATCH_LIMIT):
    if type(limit) is not int or not 1 <= limit <= timing.LOOP_BATCH_LIMIT:
        raise ValueError('completion batch must be 1..20')
    now = await f.database_now(db, now)
    payloads = await db.scalars(select(Run.lifecycle_completion_payload).where(
        Run.lifecycle_completion_payload.is_not(None), Run.lifecycle_applied_at.is_(None),
        or_(and_(Run.state == 'pending', Run.available_at <= now),
            and_(Run.state == 'running', Run.lease_until <= now)),
    ).order_by(Run.available_at, Run.run_id).limit(limit))
    return tuple(transport.Completion.model_validate(payload) for payload in payloads)


async def claim_due_completions(db, *, now, lease_seconds, limit=timing.LOOP_BATCH_LIMIT):
    """Select and lease due completions in one short transaction.

    The previous unlocked scan let every consumer read the same candidates and
    then race on the lease. `FOR UPDATE SKIP LOCKED` gives each consumer rows no
    other consumer is claiming, keeping the same `available_at, run_id` order and
    the same 20 row ceiling. Only the run lease is written here: settlement and
    anything needing the pair lock happens after this commit, in the existing
    pair then run order, so no new reverse ordering is introduced.
    """
    if type(limit) is not int or not 1 <= limit <= timing.LOOP_BATCH_LIMIT:
        raise ValueError("completion batch must be 1..20")
    if now is not None and now.tzinfo is None:
        raise ValueError("completion claim requires an aware timestamp")
    await f.begin_write(db)
    now = await f.database_now(db, now)
    rows = (
        await db.scalars(
            select(Run)
            .where(
                Run.lifecycle_completion_payload.is_not(None),
                Run.lifecycle_applied_at.is_(None),
                or_(
                    and_(Run.state == "pending", Run.available_at <= now),
                    and_(Run.state == "running", Run.lease_until <= now),
                ),
            )
            .order_by(Run.available_at, Run.run_id)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
    ).all()
    claimed = []
    for row in rows:
        event = transport.Completion.model_validate(row.lifecycle_completion_payload)
        row.state = "running"
        row.lifecycle_dispatched_at = row.lifecycle_dispatched_at or now
        row.lease_token = uuid.uuid4()
        row.lease_until = now + timedelta(seconds=lease_seconds)
        # Recovering an expired lease keeps the existing request/claimed version
        # fencing: a request that arrived meanwhile raises the request version
        # and this claim records the version it actually observed.
        row.claimed_version = row.request_version
        row.attempt_count += 1
        row.updated_at = now
        claimed.append(
            ClaimedCompletion(
                FinalizationClaim(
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
                ),
                event,
            )
        )
    await db.flush()
    return tuple(claimed)


async def claim_completion(db, *, event, now, lease_seconds, refresh_ack=True):
    """Take local execution only for an exact registered immutable command.

    A completion may arrive before its acceptance HTTP response. It fences the
    sender, which has no remaining business write, but never steals an active
    completion applier's lease.
    """
    await f.begin_write(db)
    row = await f._run(db, event.runId)
    if row is None or (
        row.lifecycle_operation_id,
        str(row.member_id),
        row.stage_uid,
        row.lifecycle_command_kind,
    ) != (event.operationId, event.userId, event.chapterUid, event.commandKind):
        return None, False
    character_uid = await db.scalar(
        select(Character.character_uid).where(Character.id == row.character_id)
    )
    if character_uid != event.characterUid:
        return None, False
    if row.lifecycle_completion_payload is not None and row.lifecycle_completion_payload['resultDigest'] != event.resultDigest:
        return None, False
    if row.lifecycle_result_digest is not None:
        applied = (
            row.lifecycle_result_digest == event.resultDigest
            and row.lifecycle_applied_at is not None
        )
        if applied and refresh_ack:
            row.lifecycle_ack_pending_token = event.claimToken
            row.lifecycle_acknowledged_at = None
            await db.flush()
        return None, applied
    now = await f.database_now(db, now)
    if (
        row.state == "running"
        and row.lifecycle_dispatched_at is not None
        and f._utc(row.lease_until) > now
    ):
        return None, False
    if (row.state == "pending" and row.last_error_code is not None
            and f._utc(row.available_at) > now):
        raise _CompletionNotDue(
            "end" if row.force_finalize or row.close_without_settlement else "check"
        )
    row.state = "running"
    row.lifecycle_dispatched_at = row.lifecycle_dispatched_at or now
    row.lease_token = uuid.uuid4()
    row.lease_until = now + timedelta(seconds=lease_seconds)
    row.claimed_version = row.request_version
    row.attempt_count += 1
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
    ), False


async def apply_completion(db, *, claim, event, now):
    # Take the pair first; ingestion's pair/call/intent/run ordering remains the
    # only business-write ordering. Claim itself committed before this point.
    await f.lock_pair(db, claim.identity.member_id, claim.identity.character_id)
    call_id = await db.scalar(
        select(Intent.call_id).where(Intent.run_id == claim.identity.run_id)
    )
    intent = None
    call = None
    if call_id is not None:
        call = await f._call(db, call_id)
        intent = await f._intent(db, call_id)
    row, now = await f._fenced(db, claim, now)
    if row is None or (
        row.lifecycle_operation_id,
        row.lifecycle_command_kind,
    ) != (event.operationId, event.commandKind):
        return AttemptOutcome.LEASE_LOST
    result = event.result
    next_due = await phase_metrics.observe('readiness',
        f._unfinished_reference_due(db, row.run_id, required_turn_no=result.cutoffTurn))
    if next_due is not None:
        return await f.record_retry(db, claim=claim, error_code="GENERATION_PENDING", now=now, next_due=next_due)
    verified_abandoned_close = (
        event.commandKind == "CLOSE_WITHOUT_SETTLEMENT"
        and result.kind == "CLOSED"
        and result.status == "ABANDONED"
    )
    if verified_abandoned_close:
        if row.settlement is not None:
            return AttemptOutcome.LEASE_LOST
        next_due = await f._unfinished_reference_due(db, row.run_id)
        if next_due is not None:
            return await f.record_retry(
                db,
                claim=claim,
                error_code="GENERATION_PENDING",
                now=now,
                next_due=next_due,
            )
        row.state = "succeeded"
        row.close_without_settlement = True
        row.completed_at = now
        row.failure_count = 0
        f._reset_failure_cap(row)
        row.last_error_code = None
        f._release(row, now)
        if (
            row.closed_reason is not None
            and call is not None
            and call.status == VideoChattingStatus.ACTIVE
            and intent is not None
            and intent.end_requested_at is None
        ):
            # 까닭이 남은 종료(상한·평가 불가·운영 명령)는 abandon_call 처럼 열린 통화도 닫는다.
            # 과금 칸은 건드리지 않는다. 사용자 종료가 남은 통화는 아래 complete_unjudged_call 이 맡는다.
            await f.close_call(db, call=call, now=now)
            intent.end_reason = "ABANDONED_REENTRY"
        if intent is not None and intent.end_reason == "ABANDONED_REENTRY":
            if intent.session_requested_at is not None:
                intent.completed_at = now
        outcome = AttemptOutcome.SUCCEEDED
    elif result.kind == "SETTLED":
        # 완료 결과는 `/finalize` 응답과 같은 점수·목표를 싣는다. 그래서 어느 경로로 정산해도
        # 원장의 점수·offset 이 같다. 4축(`result.axes`)은 080 에서 은퇴해 늘 None 이다.
        remote = Settlement(
            passed=result.settlement.outcome == "PASS",
            affinity_score=result.settlement.affinityScore,
            affinity_target=result.settlement.affinityTarget,
            reason_codes=tuple(result.settlement.reasonCodes),
            dialogue=None,
            run_id=event.runId,
            stage_uid=event.chapterUid,
        )
        outcome = await f.ingest_settlement(db, claim=claim, remote=remote, now=now)
    else:
        outcome = await f.finish_abandoned(
            db,
            claim=claim,
            now=now,
            free_chat=result.status == "COMPLETED" and result.turnLimit is None,
        )
    if outcome in (AttemptOutcome.SUCCEEDED, AttemptOutcome.NOT_EXHAUSTED):
        row.lifecycle_result_digest = event.resultDigest
        row.lifecycle_applied_at = now
        row.lifecycle_ack_pending_token = event.claimToken
        if row.lifecycle_completion_payload is not None:
            row.lifecycle_ack_pending_token = uuid.UUID(row.lifecycle_completion_payload['claimToken'])
        row.lifecycle_completion_payload = None
        row.lifecycle_request = None
        await db.flush()
        if verified_abandoned_close and call_id is not None:
            await f.complete_unjudged_call(db, call_id=call_id, now=now)
    return outcome


async def pending_acknowledgements(db):
    rows = (
        await db.execute(
            select(
                Run.lifecycle_operation_id,
                Run.lifecycle_ack_pending_token,
                Run.lifecycle_result_digest,
            )
            .where(
                Run.lifecycle_ack_pending_token.is_not(None),
                Run.lifecycle_acknowledged_at.is_(None),
                Run.lifecycle_operation_id.is_not(None),
                Run.lifecycle_applied_at.is_not(None),
            )
            .order_by(Run.lifecycle_applied_at, Run.run_id)
            .limit(20)
        )
    ).all()
    return tuple(
        {
            "operationId": operation_id,
            "claimToken": str(token),
            "resultVersion": 1,
            "resultDigest": digest,
        }
        for operation_id, token, digest in rows
    )


async def mark_acknowledged(db, *, acknowledgement, now):
    row = await db.scalar(
        select(Run)
        .where(Run.lifecycle_operation_id == acknowledgement["operationId"])
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        row is not None
        and row.lifecycle_ack_pending_token == uuid.UUID(acknowledgement["claimToken"])
        and (
            row.lifecycle_result_digest == acknowledgement["resultDigest"]
            and row.lifecycle_applied_at is not None
        )
    ):
        row.lifecycle_acknowledged_at = await f.database_now(db, now)
        row.lifecycle_ack_pending_token = None
        await db.flush()


async def flush_acknowledgements(chat: ChatSvcClients, session_factory):
    from app.services.conversation import finalization_worker as worker

    async with worker._session(session_factory) as db:
        references = await pending_acknowledgements(db)
    if not references:
        return 0
    acknowledged = await transport.acknowledge_references(chat, references)
    async with worker._session(session_factory) as db:
        for reference in references:
            if reference["operationId"] in acknowledged:
                await mark_acknowledged(db, acknowledgement=reference, now=worker.now())
        await db.commit()
    return len(acknowledged)


async def dispatch_claim(chat: ChatSvcClients, session_factory, claim):
    from app.services.conversation import finalization_worker as worker
    from app.services.common import command_stages

    try:
        async with worker._session(session_factory) as db:
            row = await db.get(Run, claim.identity.run_id)
            request = (
                dict(row.lifecycle_request)
                if row is not None and row.lifecycle_request
                else None
            )
        if request is None:
            return AttemptOutcome.LEASE_LOST
        kind = "end" if claim.force_finalize or claim.close_without_settlement else "check"
        # The command's own id is only knowable here; publish the association so a
        # Chat-side operation_id can be joined back to this run and attempt.
        command_stages.rebind(
            run_id=claim.identity.run_id, attempt=claim.attempt_count
        )
        command_stages.link(operation_id=request["operationId"])
        with command_stages.phase("http_send", command_kind=kind):
            remote = await transport.send_command(
                chat,
                claim.identity.member_id, claim.identity.run_id, request
            )
        # A bare state is the 202 shape; a settled 200 also carries the result.
        remote_state, completion = (
            (remote, None) if isinstance(remote, str) else (remote.state, remote.completion)
        )
        if remote_state == "FAILED":
            return await worker._retry(
                session_factory, claim, "LIFECYCLE_REMOTE_FAILED"
            )
        with command_stages.phase("settlement_commit", command_kind=kind):
            async with worker._session(session_factory) as db:
                sent = await mark_dispatched(
                    db, claim=claim, operation_id=request["operationId"], now=worker.now()
                )
                local = None
                if sent and completion is not None:
                    # Chat leased us the result in its 200. Store the proof and take
                    # the local applier's lease in the same transaction that released
                    # the sender's: same row, no pair lock, two commits fewer.
                    try:
                        if await receive_completion(db, event=completion, now=worker.now()):
                            local, already = await claim_completion(
                                db, event=completion, now=worker.now(), lease_seconds=timing.COMPLETION_APPLY_LEASE_SECONDS,
                                refresh_ack=False,
                            )
                            if already:
                                await db.commit()
                                return AttemptOutcome.SUCCEEDED
                            if local is not None:
                                # Apply what was stored, as the polling consumer
                                # does: a redelivery without runState keeps the
                                # one an earlier proof carried.
                                row = await db.get(Run, completion.runId)
                                if row.lifecycle_completion_payload is not None:
                                    completion = transport.Completion.model_validate(
                                        row.lifecycle_completion_payload
                                    )
                    except _CompletionNotDue:
                        # Defence only: unreachable here, because mark_dispatched
                        # cleared last_error_code in this same session, so the
                        # not-due check in claim_completion cannot trip. Kept so a
                        # future change to that ordering degrades to "keep the
                        # proof, the consumers apply it" instead of a raise.
                        local = None
                await db.commit()
        if not sent:
            return AttemptOutcome.LEASE_LOST
        if completion is None:
            return AttemptOutcome.DEFERRED
        if local is None:
            # Only receive_completion returning False lands here: the row is
            # already applied, acknowledged, or holds a different digest. Inside
            # this transaction no other applier can hold the lease and the row
            # cannot be not-due, because mark_dispatched just set the state to
            # pending and cleared last_error_code. The consumers finish whatever
            # is left from the stored proof.
            return AttemptOutcome.DEFERRED
        # Chat settled the command inside admission and leased us the result.
        # From here it takes the same apply path a polled completion takes, so
        # every fence and the ACK lane are unchanged; only the wait for a
        # consumer and a poll to meet is gone.
        progress = await _process_completion(
            chat,
            session_factory, completion, received=True, claim=local
        )
        return (
            AttemptOutcome.SUCCEEDED
            if progress is CompletionProgress.ADVANCED
            else AttemptOutcome.DEFERRED
        )
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("lifecycle.delivery_failed error_type=%s", type(exc).__name__)
        return await worker._retry(session_factory, claim, "LIFECYCLE_SEND_FAILED")


async def process_if_enabled(chat: ChatSvcClients, session_factory, claim):
    """Return None only when the compatibility execution path owns this claim."""
    from app.services.conversation import finalization_worker as worker

    if claim.lifecycle_operation_id is not None:
        return await dispatch_claim(chat, session_factory, claim)
    if not get_settings().chat_lifecycle_commands_enabled:
        return None
    async with worker._session(session_factory) as db:
        character_uid = await db.scalar(
            select(Character.character_uid).where(Character.id == claim.identity.character_id)
        )
    try:
        if get_settings().chat_event_driven_recovery_enabled:
            from app.services.character.chat_svc_control import read_control
            status = await read_control(chat, claim.identity.member_id, claim.identity.run_id,
                character_uid=character_uid, chapter_uid=claim.identity.stage_uid)
        else:
            status = await transport.read_status(chat, claim.identity.member_id, claim.identity.run_id)
    except transport.LifecycleTransportError:
        return await worker._run_unavailable(chat, session_factory, claim)
    if (
        str(status.chapterUid) != str(claim.identity.stage_uid)
        or str(status.characterUid) != str(character_uid)
    ):
        return await worker._retry(session_factory, claim, "RUN_IDENTITY_CONFLICT")
    closed = status.status in {"COMPLETED", "ABANDONED"}
    exhausted = status.remainingTurns == 0 or status.status != "ACTIVE" or getattr(status, "admissionClosed", False)
    if (
        not claim.force_finalize
        and not claim.close_without_settlement
        and not exhausted
        and not closed
    ):
        if not get_settings().chat_event_driven_recovery_enabled:
            sweep = await worker._completed_turns_available(chat, session_factory, claim)
            if sweep.unfinished:
                return await worker._retry(
                    session_factory, claim, "GENERATION_PENDING", next_due=sweep.next_due
                )
        async with worker._session(session_factory) as db:
            outcome = await f.finish_check(db, claim=claim, now=worker.now())
            await db.commit()
        return outcome
    kind = (
        "CLOSE_WITHOUT_SETTLEMENT"
        if (
            status.turnLimit is None
            or claim.close_without_settlement
            or status.status == "ABANDONED"
        )
        else "FINALIZE"
    )
    async with worker._session(session_factory) as db:
        request = await prepare_command(
            db, claim=claim, command_kind=kind, now=worker.now()
        )
        await db.commit()
    if request is None:
        return AttemptOutcome.LEASE_LOST
    return await dispatch_claim(chat, session_factory, claim)


async def _process_completion(chat: ChatSvcClients, session_factory, event, *, attempt=None, received=False, claim=None):
    from app.services.conversation import finalization_worker as worker

    from app.services.conversation import completion_diagnostics as diagnostics

    trace, trace_token = diagnostics.start_trace()
    preclaimed = claim is not None
    try:
        if not received:
            async with worker._session(session_factory) as db:
                accepted = await receive_completion(db, event=event, now=worker.now())
                await db.commit()
            if not accepted:
                return CompletionProgress.NO_WORK
        if not preclaimed:
            with phase_metrics.phase('local_claim'):
                async with worker._session(session_factory) as db:
                    claim, applied = await claim_completion(
                        db, event=event, now=worker.now(), lease_seconds=timing.COMPLETION_APPLY_LEASE_SECONDS, refresh_ack=False
                    )
                    if claim is not None:
                        row = await db.get(Run, event.runId)
                        if row.lifecycle_completion_payload is not None:
                            event = transport.Completion.model_validate(row.lifecycle_completion_payload)
                    await db.commit()
            if applied:
                # The stored result already matched; an ACK token refresh is not
                # settlement progress and must not restart the drain.
                return CompletionProgress.DUPLICATE
            if claim is None:
                return CompletionProgress.NO_WORK
        if attempt is not None:
            attempt.purpose = (
                "end"
                if claim.force_finalize or claim.close_without_settlement
                else "check"
            )
            attempt.outcome = "error"
            attempt.reason = "completion_apply_error"
        if event.runState is not None:
            from app.services.character.chat_svc_events import RunEventV1
            from app.services.conversation.run_event_application import apply_run_event, ApplyOutcome
            async with worker._session(session_factory) as db:
                outcome = await apply_run_event(db, RunEventV1.parse(event.runState))
                await db.commit()
            if outcome is ApplyOutcome.QUARANTINED:
                raise ValueError('completion terminal state was quarantined')
        judged = event.result.kind == "SETTLED"
        if get_settings().chat_event_driven_recovery_enabled:
            # No sweep sits between the barrier and the settlement here, so both
            # run under one pair lock in one transaction: the barrier is only
            # meaningful together with the settlement it protects.
            #
            # Effective lock order of this transaction:
            #   pair advisory lock
            #   -> run row via _fenced (begin_closed_reconciliation)
            #   -> unbound turn rows
            #   -> call row -> intent row
            #   -> run row again (apply_completion).
            # It cannot cycle: every call/intent writer in the codebase takes the
            # pair lock first, so nobody holds call or intent while waiting for
            # the pair lock, and the run-only lockers (claim, receive, mark, retry,
            # ack) lock nothing after the run row, so they never wait on
            # something a pair-lock holder owns.
            with phase_metrics.phase('apply'):
                async with worker._session(session_factory) as db:
                    if not await phase_metrics.observe(
                        'closed_reconciliation',
                        f.begin_closed_reconciliation(db, claim=claim, now=worker.now(), judged=judged),
                    ):
                        await db.commit()
                        if attempt is not None:
                            attempt.outcome = "lease_lost"
                            attempt.reason = "completion_lease_lost"
                        return CompletionProgress.NO_WORK
                    outcome = await apply_completion(
                        db, claim=claim, event=event, now=worker.now()
                    )
                    await db.commit()
        else:
            if not await phase_metrics.observe('closed_reconciliation', worker._begin_closed_reconciliation(
                session_factory, claim, judged=judged
            )):
                if attempt is not None:
                    attempt.outcome = "lease_lost"
                    attempt.reason = "completion_lease_lost"
                return CompletionProgress.NO_WORK
            sweep = await phase_metrics.observe('readiness', worker._completed_turns_available(
                chat,
                session_factory, claim, confirmed_closed=True
            ))
            if sweep.unfinished:
                await phase_metrics.observe("retry", worker._retry(
                    session_factory, claim, "GENERATION_PENDING", next_due=sweep.next_due
                ))
                if attempt is not None:
                    attempt.outcome = "deferred"
                    attempt.reason = trace.reason or "generation_pending"
                return CompletionProgress.DEFERRED
            # Canonical readiness and retry commit share apply_completion's pair
            # lock. An earlier unlocked observation could miss a generation commit
            # while our lease was running, then install a stale future retry due.
            with phase_metrics.phase('apply'):
                async with worker._session(session_factory) as db:
                    outcome = await apply_completion(
                        db, claim=claim, event=event, now=worker.now()
                    )
                    await db.commit()
        owner = worker._worker_for(session_factory)
        if owner is not None:
            owner.notify(event.runId)
        if attempt is not None:
            attempt.outcome = outcome.value
            attempt.reason = (
                trace.reason or "generation_pending"
                if outcome is AttemptOutcome.DEFERRED
                else None
            )
        if outcome in (AttemptOutcome.SUCCEEDED, AttemptOutcome.NOT_EXHAUSTED):
            return CompletionProgress.ADVANCED
        if outcome is AttemptOutcome.DEFERRED:
            return CompletionProgress.DEFERRED
        return CompletionProgress.NO_WORK
    except _CompletionNotDue as exc:
        if attempt is not None:
            attempt.purpose = exc.purpose
            attempt.outcome = "deferred"
            attempt.reason = "local_due_future"
        return CompletionProgress.DEFERRED
    except asyncio.CancelledError:
        if attempt is not None and attempt.purpose is not None:
            attempt.outcome = "cancelled"
            attempt.reason = "completion_apply_cancelled"
        raise
    except Exception as exc:
        logger.warning("lifecycle.apply_failed error_type=%s", type(exc).__name__)
        if attempt is not None and attempt.purpose is not None:
            attempt.outcome = "error"
            attempt.reason = "completion_apply_error"
        if claim is not None:
            await phase_metrics.observe("retry", worker._retry(session_factory, claim, "LIFECYCLE_APPLY_FAILED"))
        return CompletionProgress.NO_WORK

    finally:
        if attempt is not None and attempt.outcome == "deferred":
            diagnostics.record_pending(attempt.reason)
        diagnostics.finish_trace(trace_token)


async def consume_completion_acks(chat: ChatSvcClients, session_factory, *, poll_seconds):
    """One fixed ACK loop, independent of result receipt and application."""
    adopt_role("background")
    from app.services.conversation import finalization_worker as worker
    while True:
        acknowledged = 0
        backoff_trigger = 'completed'
        try:
            with phase_metrics.loop_trace():
                # One fixed ACK task; the task count is the bound. Its database
                # stages still take the background DB permit.
                async with asyncio.timeout(timing.LOOP_PASS_TIMEOUT_SECONDS):
                    with phase_metrics.phase('ack_batch') as batch:
                        acknowledged = await flush_acknowledgements(chat, session_factory)
                        batch.count = acknowledged or 0
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            backoff_trigger = phase_metrics._outcome(exc)
            logger.warning("lifecycle.ack_failed error_type=%s", type(exc).__name__)
        with phase_metrics.backoff(0 if acknowledged else poll_seconds, trigger_outcome=backoff_trigger):
            await asyncio.sleep(0 if acknowledged else poll_seconds)


async def consume_completions(chat: ChatSvcClients, session_factory, *, poll_seconds, flush_acks=False):
    """Drain durable local proof before claiming another finite remote batch.

    The deprecated flush_acks argument is accepted for caller compatibility;
    only consume_completion_acks performs network acknowledgements. Due scans
    also drain work after restart and rollout rollback, without HTTP waiters.
    """
    adopt_role("background")
    from app.services.conversation import finalization_worker as worker

    while True:
        runner = worker._worker_for(session_factory)
        revision = runner.completion_revision if runner is not None else None
        had_work = False
        # Each pass starts with no identity, so a span opened before this pass
        # claims anything cannot inherit the last item of the previous pass.
        command_stages.bind()
        # A gauge, not a budget: the fixed number of completion consumers is the
        # bound, so nothing waits here and the metrics below report how many
        # consumers were busy rather than how full a lane was.
        in_flight = worker.completion_in_flight
        acquire_started = time.monotonic()
        metrics = []
        backoff_trigger = 'completed'
        claimed = ()
        event = None
        try:
            with phase_metrics.loop_trace():
                async with phase_metrics.permit(in_flight.running()):
                    acquired_at = time.monotonic()
                    with phase_metrics.phase('pending_lookup'):
                        async with worker._session(session_factory) as db:
                            claimed = await claim_due_completions(
                                db, now=worker.now(), lease_seconds=timing.COMPLETION_APPLY_LEASE_SECONDS,
                                limit=LOCAL_COMPLETION_CLAIMS,
                            )
                            # An unacknowledged operation still justifies a remote
                            # claim: redelivery is how an expired ACK token is
                            # refreshed. What changed is that the duplicate it
                            # returns is no longer counted as settlement progress.
                            outstanding = bool(claimed) or await db.scalar(select(Run.run_id).where(
                                Run.lifecycle_operation_id.is_not(None),
                                Run.lifecycle_acknowledged_at.is_(None),
                            ).limit(1))
                            await db.commit()
                    claim_ms = 0.0
                    if not claimed and outstanding:
                        claim_started = time.monotonic()
                        with command_stages.phase('completion_receive'):
                            events = await phase_metrics.observe('remote_claim',
                                transport.claim_completions(chat, limit=timing.LOOP_BATCH_LIMIT), result_count=True)
                        claim_ms = (time.monotonic() - claim_started) * 1000
                        # Store the entire received batch before executing any
                        # business work. Cancellation cannot discard later proof.
                        with command_stages.phase('settlement_commit'):
                            async with worker._session(session_factory) as db:
                                for event in events:
                                    await receive_completion(db, event=event, now=worker.now())
                                await db.commit()
                        if events:
                            async with worker._session(session_factory) as db:
                                claimed = await claim_due_completions(
                                    db, now=worker.now(), lease_seconds=timing.COMPLETION_APPLY_LEASE_SECONDS,
                                    limit=LOCAL_COMPLETION_CLAIMS,
                                )
                                await db.commit()
                    for item in claimed:
                        attempt = _CompletionAttempt()
                        execution_started = time.monotonic()
                        command_stages.bind(
                            run_id=getattr(item.event, 'runId', None),
                            operation_id=getattr(item.event, 'operationId', None),
                        )
                        try:
                            async with asyncio.timeout(timing.LOOP_PASS_TIMEOUT_SECONDS):
                                with command_stages.phase('settlement_commit'):
                                    progress = await _process_completion(
                                        chat,
                                        session_factory, item.event, attempt=attempt,
                                        received=True, claim=item.claim,
                                    )
                            # Only real settlement progress drains again; a
                            # duplicate or a deferral waits for its due time.
                            had_work = had_work or progress is CompletionProgress.ADVANCED
                        except TimeoutError:
                            attempt.outcome = 'timeout'
                            attempt.reason = 'completion_apply_timeout'
                            raise
                        finally:
                            if attempt.purpose is not None:
                                metrics.append((attempt, (acquired_at-acquire_started)*1000,
                                    claim_ms, (time.monotonic()-execution_started)*1000))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            backoff_trigger = phase_metrics._outcome(exc)
            logger.warning('lifecycle.receive_failed error_type=%s', type(exc).__name__)
            had_work = False
        finally:
            event = None
            claimed = ()
            for attempt, acquire_wait_ms, claim_ms, execution_ms in metrics:
                worker.completion_events.append(worker.CompletionExecutionEvent(
                    purpose=attempt.purpose, active=in_flight.active, waiting=in_flight.waiting,
                    acquire_wait_ms=acquire_wait_ms, claim_ms=claim_ms, execution_ms=execution_ms,
                    outcome=attempt.outcome, reason=attempt.reason))
        with phase_metrics.backoff(0 if had_work else poll_seconds, trigger_outcome=backoff_trigger):
            if had_work or runner is None:
                await asyncio.sleep(0 if had_work else poll_seconds)
            else:
                await runner.wait_for_completion_change(revision, poll_seconds)
