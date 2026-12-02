"""Apply canonical generation receipts without HTTP inside the transaction."""
from datetime import UTC, datetime, timedelta
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.services.common import worker_timing as timing
from app.models import Character, ChatRunFinalization, ChatStreamTurn, ChattingHistory
from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt as Receipt
from app.services.character.chat_svc_events import RunEventV1
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.persistence import _insert_output_ready_history, _locked_room, _skip_opening_history
from app.services.chat_stream.types import StreamOperationKind, StreamTurnStatus
from app.services.conversation import finalization as f


def receipt_age_seconds(data, now) -> float | None:
    """이벤트가 확정된 뒤 지난 초. 확정 시각을 읽을 수 없으면 None."""
    try:
        committed = datetime.fromisoformat(data['committedAt'].replace('Z', '+00:00'))
    except (KeyError, TypeError, ValueError):
        return None
    return (f._utc(now) - committed.astimezone(UTC)).total_seconds()


def receipt_retry_after(data, now) -> int:
    """미뤄진 영수증을 다시 볼 때까지의 초 — 이벤트가 확정된 뒤 지난 시간에 비례(상한 있음)."""
    age = receipt_age_seconds(data, now)
    if age is None:
        return timing.RECEIPT_RETRY_SECONDS
    return timing.receipt_retry_seconds(age)


def receipt_gave_up(data, now) -> bool:
    """미뤄진 영수증을 더 기다리지 않을 나이인가. 나이를 모르면 계속 기다린다."""
    age = receipt_age_seconds(data, now)
    return age is not None and age >= timing.RECEIPT_GIVE_UP_SECONDS


class ApplyOutcome(StrEnum):
    APPLIED = 'applied'
    DUPLICATE = 'duplicate'
    DEFERRED = 'deferred'
    QUARANTINED = 'quarantined'


async def apply_run_event(db, event: RunEventV1) -> ApplyOutcome:
    """Caller commits effect and receipt together; unknown bindings remain due.

    Generation effects and complete scalar state snapshots share receipt identity fencing.
    """
    data = event.to_wire()
    now = await f.database_now(db)
    hint = await db.get(ChatRunFinalization, data['runId'])
    if hint is not None:
        await f.lock_pair(db, hint.member_id, hint.character_id)
    # The pair lock serializes history changes. ON CONFLICT also protects an
    # event ID reused across different pairs without trusting either identity.
    insert = pg_insert if db.get_bind().dialect.name == 'postgresql' else sqlite_insert
    await db.execute(insert(Receipt).values(
        event_id=data['eventId'], run_id=data['runId'], job_id=data.get('jobId'),
        attempt=data.get('attempt'), terminal_event_id=data.get('terminalEventId'),
        state_version=data['stateVersion'], turn_no=data.get('turnNo'), digest=data['digest'],
        schema_version=1, payload=data, state='deferred', ack_pending=False, next_due=now,
    ).on_conflict_do_nothing())
    receipt = await db.scalar(select(Receipt).where(Receipt.event_id == data['eventId'])
                              .with_for_update().execution_options(populate_existing=True))
    if receipt is None or receipt.digest != data['digest']:
        return ApplyOutcome.QUARANTINED
    if receipt.state == 'applied':
        return ApplyOutcome.DUPLICATE
    if receipt.state == 'quarantined':
        return ApplyOutcome.QUARANTINED

    retry = timedelta(seconds=receipt_retry_after(data, now))

    def finish(outcome, code):
        receipt.state = outcome.value
        receipt.error_code = code
        receipt.next_due = now + retry
        return outcome

    if hint is None:
        return finish(ApplyOutcome.DEFERRED, 'RUN_NOT_BOUND')
    character_uid = await db.scalar(select(Character.character_uid).where(Character.id == hint.character_id))
    if (str(hint.member_id), str(character_uid), str(hint.stage_uid)) != (
        data['ownerId'], data['characterUid'], data['chapterUid'],
    ):
        return finish(ApplyOutcome.QUARANTINED, 'RUN_IDENTITY_MISMATCH')
    if data['eventKind'] == 'ASSESSMENT_READY':
        return await _apply_assessment_chip(db, hint, data, receipt, now=now)
    if data['eventKind'] == 'RUN_STATE':
        from app.models import CallFinalizationIntent
        call_id = await db.scalar(select(CallFinalizationIntent.call_id).where(
            CallFinalizationIntent.run_id == data['runId']))
        if call_id is not None:
            await f._call(db, call_id)
            await f._intent(db, call_id)
        await f._run(db, data['runId'])
        from app.services.conversation.run_state_projection import apply_state_snapshot
        outcome, code = await apply_state_snapshot(db, data)
        if outcome != ApplyOutcome.APPLIED:
            return finish(outcome, code)
        receipt.state = 'applied'
        receipt.error_code = None
        receipt.applied_at = now
        receipt.ack_pending = True
        receipt.next_due = now
        await db.flush()
        return outcome
    identifier = data['terminalEventId']
    if (not identifier.isascii() or not identifier.isdecimal() or len(identifier) > 19
        or not 0 < int(identifier) <= 2**63 - 1 or data['attempt'] < 1):
        return finish(ApplyOutcome.QUARANTINED, 'TERMINAL_REFERENCE_INVALID')
    if data['outcome'] == 'FAILED' and len(data['errorCode']) > 64:
        return finish(ApplyOutcome.QUARANTINED, 'FAILURE_CODE_NOT_REPRESENTABLE')
    committed_failure = data['outcome'] == 'FAILED' and data['committedTurnNo'] is not None
    if committed_failure and data['committedTurnNo'] != data['turnNo']:
        return finish(ApplyOutcome.QUARANTINED, 'COMMITTED_TURN_MISMATCH')
    has_dialogue = data['outcome'] == 'READY' or committed_failure
    count = data['segmentCount']
    if (has_dialogue and not 1 <= count <= 32768
        or not has_dialogue and count != 0):
        return finish(ApplyOutcome.QUARANTINED, 'SEGMENT_COUNT_INVALID')
    turns = list(await db.scalars(select(ChatStreamTurn).where(
        ChatStreamTurn.chat_svc_run_id == data['runId'],
        ChatStreamTurn.generation_job_id == data['jobId'],
    ).limit(2)))
    if not turns:
        return finish(ApplyOutcome.DEFERRED, 'TURN_NOT_BOUND')
    if len(turns) != 1:
        return finish(ApplyOutcome.QUARANTINED, 'TURN_IDENTITY_AMBIGUOUS')
    hint_turn = turns[0]
    if hint_turn.video_chatting_id is not None:
        await f._call(db, hint_turn.video_chatting_id)
        await f._intent(db, hint_turn.video_chatting_id)
    await f._run(db, data['runId'])
    turn = await ChatStreamLedger.lock_terminal(db, turn_id=hint_turn.id)
    if (turn.member_id, turn.character_id) != (hint.member_id, hint.character_id):
        return finish(ApplyOutcome.QUARANTINED, 'TURN_OWNER_MISMATCH')
    if turn.generation_attempt < data['attempt']:
        return finish(ApplyOutcome.DEFERRED, 'ATTEMPT_NOT_BOUND')
    if turn.generation_attempt != data['attempt']:
        return finish(ApplyOutcome.QUARANTINED, 'OBSOLETE_ATTEMPT')
    kind = StreamOperationKind(turn.operation_kind)
    if (kind == StreamOperationKind.OPENING) != (data['turnNo'] == 0):
        return finish(ApplyOutcome.QUARANTINED, 'TURN_NUMBER_MISMATCH')
    target_status = 'completed' if data['outcome'] == 'READY' else 'failed'
    event_id = int(identifier)
    if turn.status in ('completed', 'failed'):
        if (turn.status, turn.terminal_event_id) != (target_status, event_id):
            return finish(ApplyOutcome.QUARANTINED, 'TERMINAL_IDENTITY_MISMATCH')
    elif turn.status == 'pending' and turn.failure_retryable is True:
        # Do not erase a durable next-attempt retry reservation.
        return finish(ApplyOutcome.DEFERRED, 'RETRY_PENDING')

    if turn.committed_turn_no is not None and (not has_dialogue or turn.committed_turn_no != data['turnNo']):
        return finish(ApplyOutcome.QUARANTINED, 'COMMITTED_TURN_MISMATCH')
    if target_status == 'failed' and turn.status == 'failed' and (
        turn.failure_code != data['errorCode'] or turn.failure_retryable is not data['retryable']
    ):
        return finish(ApplyOutcome.QUARANTINED, 'FAILURE_IDENTITY_MISMATCH')

    occurred_at = datetime.fromisoformat(data['committedAt'].replace('Z', '+00:00')).astimezone(UTC)
    if has_dialogue:
        skipped = await _skip_opening_history(db, turn, kind)
        rows = list(await db.scalars(select(ChattingHistory).where(
            ChattingHistory.chat_stream_turn_id == turn.id,
        ).order_by(ChattingHistory.chat_segment_index)))
        if rows and turn.status != target_status:
            return finish(ApplyOutcome.QUARANTINED, 'HISTORY_ALREADY_PRESENT')
        if rows or turn.status == 'completed':
            expected = ([] if skipped else ([-1] if kind == StreamOperationKind.MESSAGE else []) + list(range(count)))
            if [r.chat_segment_index for r in rows] != expected or any(
                f._utc(r.occurred_at) != occurred_at for r in rows if r.chat_segment_index >= 0
            ):
                return finish(ApplyOutcome.QUARANTINED, 'HISTORY_REFERENCE_MISMATCH')
        else:
            if not skipped:
                room = await _locked_room(db, turn.chatting_room_id)
                await _insert_output_ready_history(db, turn=turn, room=room, kind=kind,
                    segment_count=count, occurred_at=occurred_at)
        turn.committed_turn_no = data['turnNo']
        if target_status == 'completed':
            await ChatStreamLedger.mark_terminal(db, turn=turn, event_id=event_id,
                status=StreamTurnStatus.COMPLETED, attempt=data['attempt'])
        if kind == StreamOperationKind.MESSAGE:
            await f.request_terminal_check(db, turn=turn, turn_no=data['turnNo'])
    if target_status == 'failed':
        await ChatStreamLedger.record_terminal_failure(db, turn=turn, event_id=event_id,
            attempt=data['attempt'], code=data['errorCode'], retryable=data['retryable'])
    from app.services.conversation.run_state_projection import advance_applied_cursor
    await advance_applied_cursor(db, data['runId'])
    await f.wake_ready_completion(db, run_id=data['runId'])
    receipt.state = 'applied'
    receipt.error_code = None
    receipt.applied_at = now
    receipt.ack_pending = True
    receipt.next_due = now
    await db.flush()
    return ApplyOutcome.APPLIED


async def _apply_assessment_chip(db, hint, data, receipt, *, now) -> ApplyOutcome:
    """Bind the run hint to a chat-svc turn chip and reflect it in the ledger.

    Receipt state and the ledger row share this transaction; a crash between
    them leaves both absent, so a re-claim re-applies the absolute score once.
    """
    from app.models import MemberCharacter
    from app.services.character.affinity_ledger import apply_turn_chip
    bound = await db.scalar(select(MemberCharacter.member_id).where(
        MemberCharacter.member_id == hint.member_id,
        MemberCharacter.character_id == hint.character_id,
    ))
    def quarantine(code):
        receipt.state = 'quarantined'
        receipt.error_code = code
        receipt.next_due = now + timedelta(seconds=timing.RECEIPT_RETRY_SECONDS)
        return ApplyOutcome.QUARANTINED

    async def complete(outcome):
        receipt.state = 'applied'
        receipt.error_code = None
        receipt.applied_at = now
        receipt.ack_pending = True
        receipt.next_due = now
        await db.flush()
        return outcome

    if bound is None:
        return quarantine('LEDGER_ROW_MISSING')
    affinity = data['affinity']
    try:
        reflected = await apply_turn_chip(
            db, member_id=hint.member_id, character_id=hint.character_id,
            run_id=data['runId'], turn_no=data['turnNo'], score=affinity['score'],
            target=affinity['target'],
        )
    except ValueError:
        # apply_turn_chip rejects only a non-integer score; quarantine this one
        # event so the claim loop keeps draining the rest of the batch.
        return quarantine('CHIP_SCORE_INVALID')
    if not reflected:
        # The monotonic guard discarded a retransmitted (runId, turnNo). The
        # event is done: mark it applied so ACK stops the publisher resending.
        return await complete(ApplyOutcome.DUPLICATE)
    return await complete(ApplyOutcome.APPLIED)


async def apply_stream_receipt(session_factory, *, turn_id, frame, member_id, character_id, run_id):
    """The public terminal is permitted only after this exact local commit."""
    from app.services.conversation.finalization_worker import _session
    from app.services.chat_stream.persistence import terminal_is_applied
    event = RunEventV1.parse(frame.run_event)
    data = event.to_wire()
    if not receipt_matches_frame(data, frame, run_id=run_id, member_id=member_id):
        return False
    async with _session(session_factory) as db:
        await f.begin_write(db)
        if (frame.event == 'output_ready' and frame.data.get('source') == 'pinned'
            and data['turnNo'] == 0):
            from app.services.conversation.run_event_recovery import recover_event_in_transaction
            await f.lock_pair(db, member_id, character_id)
            turn = await db.get(ChatStreamTurn, turn_id)
            if turn is None or (turn.member_id, turn.character_id, turn.chat_svc_run_id, turn.operation_kind) != (
                member_id, character_id, run_id, 'opening',
            ):
                return False
            # The validated first terminal is the pinned opening's acceptance.
            # Its execution mode belongs to this immutable POST response; the
            # client message identity comes from the existing request ledger.
            manifest = {field: data[field] for field in ('ownerId','runId','jobId','attempt','terminalEventId')}
            manifest.update(clientMessageId=turn.client_message_id, turnNo=0,
                executionMode=frame.data.get('executionMode'), kind='OPENING')
            await recover_event_in_transaction(db, event, manifest)
        outcome = await apply_run_event(db, event)
        if outcome not in (ApplyOutcome.APPLIED, ApplyOutcome.DUPLICATE):
            await db.commit()  # preserve deferred/quarantined recovery metadata
            return False
        exact = await terminal_is_applied(db, turn_id=turn_id, frame=frame,
            member_id=member_id, character_id=character_id, run_id=run_id)
        ready = bool(f.ready_completions(db))
        await db.commit()
    from app.services.conversation.finalization_worker import _worker_for
    runner = _worker_for(session_factory)
    # Only a run whose completion became ready needs the consumers awake; an
    # applied event that changes no readiness used to wake every loop.
    if runner is not None and ready:
        runner.wake_completions()
    return exact


def receipt_matches_frame(data, frame, *, run_id, member_id):
    if (data['eventKind'] != 'GENERATION_TERMINAL' or (
        data['runId'], data['ownerId'], data['jobId'], data['attempt'], data['terminalEventId'],
        data['turnNo'], data['outcome'],
    ) != (run_id, str(member_id), frame.generation_job_id, frame.attempt, str(frame.event_id),
          frame.data['turnNo'], 'READY' if frame.event == 'output_ready' else 'FAILED')):
        return False
    if frame.event == 'output_ready' and data['segmentCount'] != len(frame.data['segments']):
        return False
    if frame.event == 'failed' and (data['errorCode'], data['retryable']) != (
        frame.data['errorCode'], frame.data['retryable'],
    ):
        return False
    if frame.event == 'failed' and 'committedTurnNo' in frame.data:
        if (type(frame.data['committedTurnNo']) is not int
            or frame.data['committedTurnNo'] != data['committedTurnNo']
            or not isinstance(frame.data.get('segments'), (list, tuple))
            or len(frame.data['segments']) != data['segmentCount']):
            return False
    return True
