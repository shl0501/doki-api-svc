"""Resolve lost acceptance without guessing or creating a local request identity."""
from sqlalchemy import select

from app.models import ChatRunFinalization, ChatStreamTurn
from app.services.character.chat_svc_events import validate_manifest
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.types import GenerationExecutionMode
from app.services.conversation import finalization as f
from app.services.conversation.run_event_application import ApplyOutcome, apply_run_event


async def recover_event(session_factory, event, manifest) -> bool:
    from app.services.conversation.finalization_worker import _session
    async with _session(session_factory) as db:
        await f.begin_write(db)
        recovered = await recover_event_in_transaction(db, event, manifest)
        if recovered:
            await db.commit()
    if recovered:
        from app.services.conversation.finalization_worker import _worker_for
        runner = _worker_for(session_factory)
        if runner is not None:
            runner.wake_completions()
    return recovered


async def recover_event_in_transaction(db, event, manifest) -> bool:
    """Caller owns outer commit; failed application rolls back the new binding."""
    data = event.to_wire()
    try:
        validate_manifest(manifest, data)
    except (ValueError, TypeError, KeyError):
        return False
    run = await db.get(ChatRunFinalization, data['runId'])
    if run is None or str(run.member_id) != data['ownerId']:
        return False
    await f.lock_pair(db, run.member_id, run.character_id)
    hint = await db.scalar(select(ChatStreamTurn).where(
        ChatStreamTurn.member_id == run.member_id,
        ChatStreamTurn.character_id == run.character_id,
        ChatStreamTurn.client_message_id == manifest['clientMessageId'],
        ChatStreamTurn.chat_svc_run_id == data['runId'],
    ))
    if hint is None:
        return False
    if hint.video_chatting_id is not None:
        await f._call(db, hint.video_chatting_id)
        await f._intent(db, hint.video_chatting_id)
    await f._run(db, data['runId'])
    turn = await ChatStreamLedger.lock_terminal(db, turn_id=hint.id)
    if (turn.operation_kind != manifest['kind'].lower()
        or (turn.operation_kind == 'opening') != (manifest['turnNo'] == 0)):
        return False
    initial = (turn.status == 'pending' and turn.generation_attempt == 0
               and turn.generation_job_id is None and turn.execution_mode is None
               and data['attempt'] == 1 and turn.committed_turn_no is None)
    retry = (turn.status == 'pending' and turn.failure_retryable is True
             and turn.generation_job_id == data['jobId']
             and data['attempt'] == turn.generation_attempt + 1 and turn.committed_turn_no is None)
    current = (turn.generation_job_id == data['jobId']
               and turn.generation_attempt == data['attempt']
               and turn.execution_mode == manifest['executionMode'])
    if not (initial or retry or current):
        return False
    # Bind and receipt/effect apply share one savepoint. A quarantined or
    # deferred result cannot leave behind a newly guessed ledger binding.
    transaction = await db.begin_nested()
    await ChatStreamLedger.bind_terminal_attempt(db, turn=turn,
        event_id=int(data['terminalEventId']), generation_job_id=data['jobId'],
        attempt=data['attempt'], execution_mode=GenerationExecutionMode(manifest['executionMode']),
        run_id=data['runId'])
    outcome = await apply_run_event(db, event)
    if outcome not in (ApplyOutcome.APPLIED, ApplyOutcome.DUPLICATE):
        await transaction.rollback()
        return False
    await transaction.commit()
    return True
