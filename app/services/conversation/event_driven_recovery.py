"""Finite due leases recover exact accepted attempts independently of observers."""
from app.services.character.chat_svc_http import ChatSvcClients
import asyncio
import logging
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import or_, select, update

from app.services.common import worker_timing as timing
from app.models import ChatStreamTurn as Turn
from app.services.character import chat_svc_recovery as transport
from app.services.conversation import finalization as f
from app.services.conversation.run_event_application import apply_run_event, ApplyOutcome
from app.services.common.db_work_budget import adopt_role

logger = logging.getLogger(__name__)
def lease_seconds():
    from app.config import get_settings
    settings = get_settings()
    return (
        timing.LOOP_PASS_TIMEOUT_SECONDS
        + 2 * settings.call_finalization_db_timeout_seconds
        + 2 * settings.db_cleanup_timeout_seconds
        + timing.RECOVERY_LEASE_MARGIN_SECONDS
    )


async def schedule_turn_recovery(db, turn_id, due_at):
    """One durable due intent; callers serialize the turn's admission transition."""
    if due_at.utcoffset() is None:
        raise ValueError('recovery due time must have a timezone')
    turn = await db.get(Turn, turn_id)
    if turn is None or turn.status not in ('pending', 'streaming'):
        return
    first = turn.recovery_owner_version is None
    turn.recovery_owner_version = 1
    if turn.reconcile_claim_token is None:
        current = f._utc(turn.reconcile_available_at)
        turn.reconcile_available_at = due_at if first or current.year == 1970 else min(current, due_at)
    await db.flush()


async def _claim(session_factory, limit, *, owned_only=False):
    from app.services.conversation.finalization_worker import _session
    async with _session(session_factory) as db:
        await f.begin_write(db)
        now = await f.database_now(db)
        turns = list(await db.scalars(select(Turn).where(
            Turn.recovery_owner_version == 1 if owned_only else True,
            Turn.status.in_(('pending', 'streaming')), Turn.chat_svc_run_id.is_not(None),
            Turn.reconcile_quarantined_at.is_(None), Turn.reconcile_available_at <= now,
            or_(Turn.reconcile_claim_token.is_(None), Turn.reconcile_lease_until <= now),
        ).order_by(Turn.reconcile_available_at, Turn.id).limit(limit).with_for_update(skip_locked=True)))
        for turn in turns:
            turn.recovery_owner_version = 1
            turn.reconcile_claim_token = uuid4()
            turn.reconcile_lease_until = now + timedelta(seconds=lease_seconds())
            turn.reconcile_available_at = turn.reconcile_lease_until
        await db.commit()
        return turns


async def _defer(session_factory, observed, code, *, quarantine=False):
    from app.services.conversation.finalization_worker import _session
    async with _session(session_factory) as db:
        now = await f.database_now(db)
        misses = min(observed.reconcile_miss_count + 1, timing.RECOVERY_MISS_CAP)
        await db.execute(update(Turn).where(
            Turn.id == observed.id, Turn.status == observed.status,
            Turn.generation_job_id == observed.generation_job_id,
            Turn.generation_attempt == observed.generation_attempt,
            Turn.reconcile_claim_token == observed.reconcile_claim_token,
            Turn.reconcile_lease_until > now,
        ).values(reconcile_claim_token=None, reconcile_lease_until=None,
            reconcile_available_at=now + timedelta(seconds=timing.recovery_backoff_seconds(misses)),
            reconcile_miss_count=misses, reconcile_error_code=code,
            reconcile_quarantined_at=now if quarantine else None))
        await db.commit()
    if quarantine:
        logger.warning('generation recovery quarantined', extra={'error_code': code})


async def _legacy_recovery(chat: ChatSvcClients, session_factory, turn):
    from app.services.chat_stream.errors import ChatStreamRejected
    from app.services.conversation.errors import CallFinalizationInProgress
    from app.services.chat_stream.retrieval import refresh_for_dispatch
    from app.services.conversation.finalization_worker import wake_completion_consumers
    try:
        from app.models.chatting.chat_run_control_projection import ChatRunControlProjection as Control
        from app.services.conversation.finalization_worker import _session
        async with _session(session_factory) as db:
            control = await db.get(Control, turn.chat_svc_run_id)
            closed = control is not None and control.admission_closed and control.status in ('COMPLETED', 'ABANDONED')
        if closed:
            from app.services.chat_stream import retrieval
            from app.services.chat_stream.persistence import persist_terminal_attempt
            code, body = (await retrieval._read_many(chat, [turn], cache={}))[turn.id]
            if code == 404:
                if await retrieval._retire_unadmitted_closed_turn(lambda: _session(session_factory), turn):
                    wake_completion_consumers(session_factory)
                    return
            elif code == 200 and isinstance(body, dict):
                terminal = retrieval._terminal_frame(turn, body)
                if terminal is not None:
                    frame, occurred_at, mode = terminal
                    if turn.status == 'pending' and turn.failure_retryable is True and frame.attempt <= turn.generation_attempt:
                        if not retrieval._is_exact_previous_failure(turn, frame) or mode.value != turn.execution_mode:
                            raise ValueError('closed retry reference conflicts')
                        if await retrieval._retire_closed_retry(lambda: _session(session_factory), turn, frame, canonical_closed=True):
                            wake_completion_consumers(session_factory)
                            return
                    else:
                        result = await persist_terminal_attempt(lambda: _session(session_factory), turn.id, frame,
                            occurred_at=occurred_at, run_id=turn.chat_svc_run_id, execution_mode=mode)
                        if result.persistence is None or result.persistence.value == 'rejected':
                            raise ValueError('closed generation reference conflicts')
                        wake_completion_consumers(session_factory)
            await _defer(session_factory, turn, 'LEGACY_RESULT_PENDING')
            return
        from app.services.chat_stream import retrieval
        # An open run's unacknowledged target attempt settles only by fence,
        # exactly as the reconcile sweep does; a finite read alone never can.
        if await retrieval.fence_if_unacknowledged(chat, lambda: _session(session_factory), turn):
            wake_completion_consumers(session_factory)
            return
        await refresh_for_dispatch(chat, session_factory, turn_id=turn.id)
        wake_completion_consumers(session_factory)
    except ValueError:
        await _defer(session_factory, turn, 'LEGACY_RESULT_INVALID', quarantine=True)
    except (ChatStreamRejected, CallFinalizationInProgress) as exc:
        invalid = exc.code == 'CHAT_HISTORY_INVALID_RESULT'
        await _defer(session_factory, turn, 'LEGACY_RESULT_INVALID' if invalid else 'LEGACY_RESULT_PENDING', quarantine=invalid)
    except Exception:
        await _defer(session_factory, turn, 'LEGACY_RESULT_UNAVAILABLE')
    else:
        # No-op if the terminal transaction has already invalidated this lease.
        await _defer(session_factory, turn, 'LEGACY_RESULT_PENDING')


def _reference(turn):
    return dict(ownerId=str(turn.member_id), runId=turn.chat_svc_run_id,
        jobId=turn.generation_job_id, attempt=turn.generation_attempt,
        clientMessageId=turn.client_message_id, executionMode=turn.execution_mode)


async def recover_due_turns(chat: ChatSvcClients, session_factory, limit=timing.LOOP_BATCH_LIMIT, *, owned_only=False):
    from app.services.conversation.finalization_worker import _session
    if type(limit) is not int or not 1 <= limit <= timing.LOOP_BATCH_LIMIT:
        raise ValueError('recovery limit must be 1..20')
    async with asyncio.timeout(timing.LOOP_PASS_TIMEOUT_SECONDS):
        turns = await _claim(session_factory, limit, owned_only=owned_only)
        if not turns:
            return 0
        # A pending submitted retry has not pinned its successor mode yet.
        known = [turn for turn in turns if turn.status == 'streaming'
                 and turn.generation_job_id and turn.generation_attempt > 0 and turn.execution_mode]
        try:
            if known:
                try:
                    results = await transport.recover_generations(chat, [_reference(turn) for turn in known])
                except transport.RecoveryTransportError:
                    results = [(None, 'RECOVERY_UNAVAILABLE')] * len(known)
                for turn, (event, error) in zip(known, results, strict=True):
                    if event is not None:
                        async with _session(session_factory) as db:
                            await f.begin_write(db)
                            outcome = await apply_run_event(db, event)
                            await db.commit()
                        if outcome in (ApplyOutcome.APPLIED, ApplyOutcome.DUPLICATE):
                            from app.services.conversation.finalization_worker import _worker_for
                            runner = _worker_for(session_factory)
                            if runner is not None:
                                runner.wake_completions()
                            continue
                        await _defer(session_factory, turn, 'RECEIPT_APPLY_' + outcome.value.upper(),
                            quarantine=outcome == ApplyOutcome.QUARANTINED)
                    elif error == 'GENERATION_RECEIPT_UNAVAILABLE':
                        await _legacy_recovery(chat, session_factory, turn)
                    else:
                        await _defer(session_factory, turn, error or 'GENERATION_PENDING',
                            quarantine=error in {'GENERATION_NOT_FOUND', 'GENERATION_IDENTITY_CONFLICT'})
            for turn in turns:
                if turn not in known:
                    await _legacy_recovery(chat, session_factory, turn)
            return len(turns)
        finally:
            turns.clear()
            known.clear()


async def consume_recovery(chat: ChatSvcClients, session_factory, *, poll_seconds):
    adopt_role("background")
    from app.config import get_settings
    from app.services.conversation.run_marker_recovery import recover_legacy_markers
    while True:
        count = 0
        try:
            owned_only = not get_settings().chat_event_driven_recovery_enabled
            # One fixed task runs both kinds in turn, so the sequence itself is
            # the bound; a permit around each kind added nothing. Each kind's
            # database stages still take the background DB permit.
            count = await recover_due_turns(chat, session_factory, owned_only=owned_only)
            count += await recover_legacy_markers(chat, session_factory, owned_only=owned_only)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning('generation recovery poll failed', extra={'error_type': type(exc).__name__})
        await asyncio.sleep(0 if count else poll_seconds)
