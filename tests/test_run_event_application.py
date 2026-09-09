import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import Character, ChatRunFinalization, ChatStreamTurn, ChattingHistory
from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt
from app.services.character.chat_svc_events import RunEventV1
from app.services.conversation.run_event_application import apply_run_event, ApplyOutcome
from tests.test_chat_stream_persistence import maker, _seed_turn, _bind_attempt


def signed(payload):
    payload = dict(payload)
    payload.pop('digest', None)
    payload['digest'] = hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode()).hexdigest()
    return payload


async def seed_event(maker):
    turn_id, room_id = await _seed_turn(maker)
    await _bind_attempt(maker, turn_id)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.chat_svc_run_id = 'run-events-1'
        character = await db.get(Character, turn.character_id)
        stage = uuid4()
        db.add(ChatRunFinalization(run_id='run-events-1', member_id=turn.member_id,
            character_id=turn.character_id, stage_uid=stage))
        await db.commit()
        data = dict(eventId='generation:7', eventKind='GENERATION_TERMINAL', schemaVersion=1,
            ownerId=str(turn.member_id), runId='run-events-1', characterUid=str(character.character_uid),
            chapterUid=str(stage), stateVersion=1, committedAt='2026-09-09T00:00:00Z',
            jobId='job-1', attempt=1, turnNo=1, terminalEventId='7', outcome='READY',
            segmentCount=2, canonicalResultRef=dict(ownerId=str(turn.member_id), runId='run-events-1',
                jobId='job-1', attempt=1, terminalEventId='7'))
    return turn_id, signed(data)


async def test_receipt_and_history_are_atomic_and_twenty_replays_have_one_effect(maker):
    turn_id, payload = await seed_event(maker)
    event = RunEventV1.parse(payload)
    async with maker() as db:
        assert await apply_run_event(db, event) == ApplyOutcome.APPLIED
        await db.rollback()
    async with maker() as db:
        assert await db.get(ChatRunEventReceipt, payload['eventId']) is None
        assert not list(await db.scalars(select(ChattingHistory)))
        assert (await db.get(ChatStreamTurn, turn_id)).status == 'streaming'
    for n in range(20):
        async with maker() as db:
            assert await apply_run_event(db, event) == (ApplyOutcome.APPLIED if n == 0 else ApplyOutcome.DUPLICATE)
            await db.commit()
    async with maker() as db:
        receipt = await db.get(ChatRunEventReceipt, payload['eventId'])
        assert receipt.applied_at is not None
        assert receipt.ack_pending
        rows = list(await db.scalars(select(ChattingHistory).order_by(ChattingHistory.chat_segment_index)))
        assert [row.chat_segment_index for row in rows] == [-1, 0, 1]
        assert all(row.content is None for row in rows)
        assert all(row.occurred_at.replace(tzinfo=UTC) == datetime(2026, 9, 9, tzinfo=UTC) for row in rows[1:])
        turn = await db.get(ChatStreamTurn, turn_id)
        assert (turn.status, turn.terminal_event_id) == ('completed', 7)


@pytest.mark.parametrize('field,value', [('ownerId', '999'), ('characterUid', str(uuid4())),
    ('chapterUid', str(uuid4())), ('attempt', 0), ('terminalEventId', 'not-integer')])
async def test_wrong_identity_or_unrepresentable_reference_never_applies(maker, field, value):
    _, payload = await seed_event(maker)
    payload[field] = value
    if field in payload['canonicalResultRef']:
        payload['canonicalResultRef'][field] = value
    async with maker() as db:
        outcome = await apply_run_event(db, RunEventV1.parse(signed(payload)))
        assert outcome == ApplyOutcome.QUARANTINED
        await db.commit()
        assert not list(await db.scalars(select(ChattingHistory)))


async def test_same_event_id_different_valid_digest_cannot_change_effect(maker):
    _, payload = await seed_event(maker)
    async with maker() as db:
        await apply_run_event(db, RunEventV1.parse(payload))
        await db.commit()
    payload['segmentCount'] = 3
    async with maker() as db:
        assert await apply_run_event(db, RunEventV1.parse(signed(payload))) == ApplyOutcome.QUARANTINED
        await db.commit()
        assert len(list(await db.scalars(select(ChattingHistory)))) == 3


def test_wire_digest_is_required_and_mismatch_is_rejected():
    with pytest.raises(ValueError):
        RunEventV1.parse({})


async def test_failed_receipt_keeps_no_history_and_is_idempotent(maker):
    turn_id, payload = await seed_event(maker)
    payload.update(outcome='FAILED', errorCode='TEST_FAILURE', retryable=False,
                   committedTurnNo=None, canonicalResultRef=None, segmentCount=0)
    event = RunEventV1.parse(signed(payload))
    async with maker() as db:
        assert await apply_run_event(db, event) == ApplyOutcome.APPLIED
        await db.commit()
    async with maker() as db:
        assert await apply_run_event(db, event) == ApplyOutcome.DUPLICATE
        await db.commit()
        turn = await db.get(ChatStreamTurn, turn_id)
        assert (turn.status, turn.failure_code, turn.failure_retryable) == ('failed', 'TEST_FAILURE', False)
        assert not list(await db.scalars(select(ChattingHistory)))


async def test_committed_failure_applies_history_once_and_blocks_local_retry(maker):
    from app.services.chat_stream.ledger import ChatStreamLedger
    turn_id, payload = await seed_event(maker)
    payload.update(outcome='FAILED', errorCode='POST_COMMIT_FAILURE', retryable=True, committedTurnNo=1)
    event = RunEventV1.parse(signed(payload))
    for expected in (ApplyOutcome.APPLIED, ApplyOutcome.DUPLICATE):
        async with maker() as db:
            assert await apply_run_event(db, event) == expected
            await db.commit()
    async with maker() as db:
        receipt = await db.get(ChatRunEventReceipt, payload['eventId'])
        receipt.payload = None  # ACK compaction cannot erase the retry fence.
        await db.commit()
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == 'failed'
        assert turn.failure_retryable is True  # Preserve the original provider hint.
        assert turn.committed_turn_no == 1
        assert await ChatStreamLedger.mark_retry_submitted(db, turn=turn) is False
        assert turn.status == 'failed'
        rows = list(await db.scalars(select(ChattingHistory).order_by(ChattingHistory.chat_segment_index)))
        assert [row.chat_segment_index for row in rows] == [-1, 0, 1]
        assert all(row.content is None for row in rows)


async def test_committed_failure_rejects_mismatched_committed_turn(maker):
    _, payload = await seed_event(maker)
    payload.update(outcome='FAILED', errorCode='POST_COMMIT_FAILURE', retryable=True, committedTurnNo=2)
    async with maker() as db:
        assert await apply_run_event(db, RunEventV1.parse(signed(payload))) == ApplyOutcome.QUARANTINED
        assert not list(await db.scalars(select(ChattingHistory)))


@pytest.mark.parametrize('mutation', ['digest', 'extra', 'boolean-attempt', 'reference', 'non-utc'])
async def test_wire_rejects_corrupt_or_noncanonical_receipts(maker, mutation):
    _, payload = await seed_event(maker)
    if mutation == 'digest':
        payload['digest'] = '0' * 64
    elif mutation == 'extra':
        payload['dialogue'] = 'must not be accepted'
        payload = signed(payload)
    elif mutation == 'boolean-attempt':
        payload['attempt'] = True
        payload['canonicalResultRef']['attempt'] = True
        payload = signed(payload)
    elif mutation == 'reference':
        payload['canonicalResultRef']['jobId'] = 'another-job'
        payload = signed(payload)
    else:
        payload['committedAt'] = '2026-09-09T00:00:00+09:00'
        payload = signed(payload)
    with pytest.raises(ValueError):
        RunEventV1.parse(payload)

async def test_dispatch_refresh_applies_committed_failure_before_retry(maker, monkeypatch):
    from app.services.character import chat_svc
    from app.services.chat_stream.retrieval import refresh_for_dispatch
    from app.services.chat_stream.ledger import ChatStreamLedger
    turn_id, payload = await seed_event(maker)
    payload.update(outcome='FAILED', errorCode='POST_COMMIT_FAILURE', retryable=True, committedTurnNo=1)
    payload = signed(payload)
    async def result(*args):
        return 200, dict(runId=payload['runId'], clientMessageId='client-1', generationJobId='job-1',
            turnNo=1, attempt=1, executionMode='worker', status='failed', userMessage='안녕',
            terminal=dict(eventId=7, eventType='failed', occurredAt=payload['committedAt'],
                data=dict(errorCode='POST_COMMIT_FAILURE', retryable=True, attempt=1,
                    committedTurnNo=1, segments=[{'segmentId':'a','text':'one'},{'segmentId':'b','text':'two'}],
                    runEvent=payload)))
    monkeypatch.setattr(chat_svc, 'generation_result', result)
    await refresh_for_dispatch(maker, turn_id=turn_id)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.committed_turn_no == 1
        assert await ChatStreamLedger.mark_retry_submitted(db, turn=turn) is False
        assert len(list(await db.scalars(select(ChattingHistory)))) == 3

async def test_pinned_opening_first_terminal_binds_and_applies_without_accepted_frame(maker, monkeypatch):
    from app.services.chat_stream.types import NormalizedStreamFrame
    from app.services.conversation.run_event_application import apply_stream_receipt
    from app.services.character import chat_svc
    turn_id, payload = await seed_event(maker)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.operation_kind = 'opening'
        turn.status = 'pending'
        turn.generation_job_id = None
        turn.generation_attempt = 0
        turn.execution_mode = None
        turn.last_event_id = 0
        member_id, character_id = turn.member_id, turn.character_id
        await db.commit()
    payload['turnNo'] = 0
    payload = signed(payload)
    frame = NormalizedStreamFrame(raw=b'', event='output_ready', event_id=7,
        generation_job_id='job-1', attempt=1, terminal=True, run_event=payload,
        data=dict(turnNo=0, source='pinned', executionMode='inline',
            segments=[{'segmentId':'a','text':'hello'},{'segmentId':'b','text':'there'}]))
    async def no_get(*args, **kwargs):
        raise AssertionError('first pinned terminal should not need canonical GET')
    monkeypatch.setattr(chat_svc, 'generation_result', no_get)
    assert await apply_stream_receipt(maker, turn_id=turn_id, frame=frame,
        member_id=member_id, character_id=character_id, run_id=payload['runId'])
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert (turn.status, turn.generation_job_id, turn.generation_attempt, turn.execution_mode) == ('completed','job-1',1,'inline')
        assert [row.chat_segment_index for row in await db.scalars(select(ChattingHistory).order_by(ChattingHistory.chat_segment_index))] == [0,1]
