"""Restartable exact-receipt backfill; never infer dialogue order from history."""
from app.services.character.chat_svc_http import ChatSvcClients
from sqlalchemy import String, cast, select

from app.services.common import worker_timing as timing
from app.models import ChatRunFinalization, ChatStreamTurn
from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt as Receipt
from app.services.conversation import finalization as f


async def backfill_committed_markers(db, run_id, *, limit=100, after_id=None):
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError('marker recovery batch must be 1..1000')
    if after_id is not None and (not isinstance(after_id, str) or not 1 <= len(after_id) <= 128):
        raise ValueError('invalid marker recovery cursor')
    run = await db.get(ChatRunFinalization, run_id)
    if run is None:
        return 0, None
    await f.lock_pair(db, run.member_id, run.character_id)
    turn = ChatStreamTurn
    query = select(turn, Receipt.turn_no).join(Receipt, (
        (turn.chat_svc_run_id == Receipt.run_id) & (turn.generation_job_id == Receipt.job_id)
        & (turn.generation_attempt == Receipt.attempt)
        & (cast(turn.terminal_event_id, String) == Receipt.terminal_event_id)
    )).where(turn.chat_svc_run_id == run_id, turn.member_id == run.member_id,
        turn.character_id == run.character_id, turn.status == 'completed',
        turn.committed_turn_no.is_(None), Receipt.state == 'applied', Receipt.turn_no >= 0)
    if after_id is not None:
        query = query.where(turn.id > after_id)
    rows = (await db.execute(query.order_by(turn.id).limit(limit).with_for_update(of=turn))).all()
    for row, number in rows:
        row.committed_turn_no = number
    await db.flush()
    return len(rows), rows[-1][0].id if rows else None


from app.services.character import chat_svc


async def recover_legacy_markers(chat: ChatSvcClients, session_factory, limit=timing.LOOP_BATCH_LIMIT, *, owned_only=False):
    """Bounded exact canonical batches for completed pre-receipt references."""
    import asyncio
    from collections import defaultdict
    from datetime import timedelta
    from uuid import uuid4
    from sqlalchemy import or_
    from app.services.character.chat_svc_batch import GenerationReference, ChatSvcBatchInvalid, ChatSvcBatchTooLarge
    from app.services.chat_stream.types import GenerationExecutionMode
    from app.services.chat_stream.persistence import persist_terminal_attempt
    from app.services.chat_stream.retrieval import _terminal_frame
    from app.services.conversation.finalization_worker import _session
    from app.services.conversation.event_driven_recovery import _defer, lease_seconds
    if type(limit) is not int or not 1 <= limit <= timing.LOOP_BATCH_LIMIT:
        raise ValueError('legacy marker batch must be 1..20')
    async with asyncio.timeout(timing.LOOP_PASS_TIMEOUT_SECONDS):
        async with _session(session_factory) as db:
            await f.begin_write(db)
            now = await f.database_now(db)
            turns = list(await db.scalars(select(ChatStreamTurn).where(
                ChatStreamTurn.recovery_owner_version == 1 if owned_only else True,
                ChatStreamTurn.status == 'completed', ChatStreamTurn.committed_turn_no.is_(None),
                ChatStreamTurn.reconcile_quarantined_at.is_(None), ChatStreamTurn.reconcile_available_at <= now,
                or_(ChatStreamTurn.reconcile_claim_token.is_(None), ChatStreamTurn.reconcile_lease_until <= now),
            ).order_by(ChatStreamTurn.reconcile_available_at, ChatStreamTurn.id).limit(limit).with_for_update(skip_locked=True)))
            for turn in turns:
                turn.recovery_owner_version = 1
                turn.reconcile_claim_token = uuid4()
                turn.reconcile_lease_until = now + timedelta(seconds=lease_seconds())
                turn.reconcile_available_at = turn.reconcile_lease_until
            await db.commit()
        grouped = defaultdict(list)
        try:
            for turn in turns:
                try:
                    ref = GenerationReference(turn.chat_svc_run_id, turn.client_message_id, turn.generation_job_id,
                        turn.generation_attempt, turn.terminal_event_id, GenerationExecutionMode(turn.execution_mode))
                    grouped[turn.member_id].append((turn, ref))
                except (TypeError, ValueError):
                    await _defer(session_factory, turn, 'LEGACY_REFERENCE_INVALID', quarantine=True)
            for member_id, group in grouped.items():
                refs = tuple(ref for _, ref in group)
                try:
                    results = await chat_svc.batch_generation_results(
                        chat, refs, member_id=member_id, rest=chat.recovery
                    )
                    if len(results) != len(refs) or any(result.reference != ref for ref, result in zip(refs, results, strict=True)):
                        raise ChatSvcBatchInvalid('legacy marker batch identity mismatch')
                except (ChatSvcBatchInvalid, ChatSvcBatchTooLarge):
                    for turn, _ in group:
                        await _defer(session_factory, turn, 'LEGACY_BATCH_INVALID', quarantine=True)
                    continue
                except Exception:
                    for turn, _ in group:
                        await _defer(session_factory, turn, 'LEGACY_BATCH_UNAVAILABLE')
                    continue
                for (turn, ref), result in zip(group, results, strict=True):
                    try:
                        terminal = _terminal_frame(turn, result.body)
                        if terminal is None:
                            raise ValueError('completed reference has no terminal')
                        frame, occurred_at, mode = terminal
                        if (frame.event != 'output_ready' or frame.event_id != ref.terminal_event_id
                            or frame.attempt != ref.attempt or frame.generation_job_id != ref.generation_job_id or mode != ref.execution_mode):
                            raise ValueError('legacy terminal mismatch')
                        applied = await persist_terminal_attempt(lambda: _session(session_factory), turn.id, frame,
                            occurred_at=occurred_at, run_id=ref.run_id, execution_mode=mode)
                        if applied.persistence is None or applied.persistence.value == 'rejected':
                            raise ValueError('legacy terminal rejected')
                    except ValueError:
                        await _defer(session_factory, turn, 'LEGACY_RESULT_INVALID', quarantine=True)
                    except Exception:
                        await _defer(session_factory, turn, 'LEGACY_APPLY_UNAVAILABLE')
                    else:
                        await _defer(session_factory, turn, None)
                        from app.services.conversation.finalization_worker import wake_completion_consumers
                        wake_completion_consumers(session_factory)
            return len(turns)
        finally:
            turns.clear()
            grouped.clear()
