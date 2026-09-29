"""Project complete scalar snapshots without inventing settlement or skipping gaps."""
from datetime import timedelta

from sqlalchemy import select

from app.services.common import worker_timing as timing
from app.models.chatting.chat_run_control_projection import ChatRunControlProjection as Control
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services.conversation import finalization as f

CURSOR_BATCH = 100
TERMINAL_STATUSES = {'COMPLETED', 'ABANDONED'}


async def advance_applied_cursor(db, run_id):
    control = await db.get(Control, run_id)
    if control is None:
        return None
    numbers = list(await db.scalars(select(ChatStreamTurn.committed_turn_no).where(
        ChatStreamTurn.chat_svc_run_id == run_id,
        ChatStreamTurn.committed_turn_no > control.applied_through_turn,
        ChatStreamTurn.status.in_(('completed', 'failed')),
    ).distinct().order_by(ChatStreamTurn.committed_turn_no).limit(CURSOR_BATCH)))
    for number in numbers:
        if number != control.applied_through_turn + 1:
            break
        control.applied_through_turn = number
    await db.flush()
    return control


async def completion_projection_due(db, run_id, *, required_turn_no=None):
    from app.config import get_settings
    from app.services.conversation.run_marker_recovery import backfill_committed_markers
    if await db.get(Control, run_id) is not None or get_settings().chat_run_events_enabled:
        await backfill_committed_markers(db, run_id, limit=CURSOR_BATCH)
    control = await advance_applied_cursor(db, run_id)
    from app.services.conversation.completion_diagnostics import record_readiness
    if control is None and not get_settings().chat_run_events_enabled:
        record_readiness(None)
        return None
    if (control is not None and control.status in TERMINAL_STATUSES and control.admission_closed
        and control.applied_through_turn >= max(control.used_turns, control.cutoff_turn or 0, required_turn_no or 0)):
        record_readiness(None)
        return None
    reason = ("control_missing" if control is None else
              "control_nonterminal" if control.status not in TERMINAL_STATUSES else
              "admission_open" if not control.admission_closed else "cursor_gap")
    record_readiness(reason)
    return await f.database_now(db) + timedelta(seconds=timing.RECEIPT_RETRY_SECONDS)


async def apply_state_snapshot(db, data):
    from app.services.conversation.run_event_application import ApplyOutcome
    if (data['status'] not in {'ACTIVE', 'RESOLVING', *TERMINAL_STATUSES}
        or data['assessedThroughTurn'] > data['usedTurns']
        or (data['cutoffTurn'] is not None and data['cutoffTurn'] > data['usedTurns'])
        or (data['status'] in TERMINAL_STATUSES and not data['admissionClosed'])):
        return ApplyOutcome.QUARANTINED, 'STATE_SNAPSHOT_INVALID'
    control = await db.get(Control, data['runId'])
    if control is not None:
        if control.content_ref != data['contentRef']:
            return ApplyOutcome.QUARANTINED, 'CONTENT_PIN_MISMATCH'
        if control.state_version == data['stateVersion'] and control.state_digest != data['digest']:
            return ApplyOutcome.QUARANTINED, 'STATE_VERSION_CONFLICT'
    newer = control is None or control.state_version < data['stateVersion']
    if newer:
        values = dict(state_version=data['stateVersion'], state_digest=data['digest'],
            admission_closed=data['admissionClosed'], status=data['status'], turn_limit=data['turnLimit'],
            used_turns=data['usedTurns'], assessed_through_turn=data['assessedThroughTurn'],
            cutoff_turn=data['cutoffTurn'], content_ref=data['contentRef'])
        if control is None:
            control = Control(run_id=data['runId'], applied_through_turn=0, **values)
            db.add(control)
        else:
            for key, value in values.items():
                setattr(control, key, value)
        await db.flush()
    await advance_applied_cursor(db, data['runId'])
    if data['status'] in TERMINAL_STATUSES:
        if (control.applied_through_turn < max(data['usedTurns'], data['cutoffTurn'] or 0)
            or await f._unfinished_reference_due(db, data['runId']) is not None):
            return ApplyOutcome.DEFERRED, 'GENERATION_PROJECTION_PENDING'
        await f.wake_ready_completion(db, run_id=data['runId'])
        # This only wakes the existing canonical lifecycle/settlement path.
        await f.request_run(db, run_id=data['runId'])
    elif newer:
        from app.config import get_settings
        if get_settings().chat_event_driven_recovery_enabled and (
            control.status != 'ACTIVE' or control.admission_closed
            or (control.turn_limit is not None and control.used_turns >= control.turn_limit)
        ):
            await f.request_run(db, run_id=data['runId'])
    return ApplyOutcome.APPLIED, None
