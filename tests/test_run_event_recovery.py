from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.models import ChatStreamTurn, ChattingHistory
from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt
from app.services.character import chat_svc_events as transport
from app.services.conversation.run_event_consumer import consume_once
from tests.test_run_event_application import maker, seed_event
from tests.chat_clients import make_chat


async def lost_acceptance(maker):
    turn_id, payload = await seed_event(maker)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.generation_job_id = None
        turn.generation_attempt = 0
        turn.execution_mode = None
        turn.status = 'pending'
        turn.last_event_id = 0
        await db.commit()
    manifest = {key: payload[key] for key in ('ownerId','runId','jobId','attempt','terminalEventId')}
    manifest.update(clientMessageId='client-1', turnNo=1, executionMode='worker', kind='MESSAGE')
    return turn_id, payload, manifest


async def test_lost_accepted_recovers_existing_turn_and_history_atomically(maker, monkeypatch):
    turn_id, payload, manifest = await lost_acceptance(maker)
    event = transport.RunEventV1.parse(payload)
    claim = transport.ClaimedRunEvent(event, str(uuid4()), datetime.now(UTC) + timedelta(seconds=120))
    async def claims(chat, **kwargs):
        return [claim]
    async def resolve(chat, events):
        assert events == [event]
        async with maker() as db:
            receipt = await db.get(ChatRunEventReceipt, payload['eventId'])
            assert receipt.state == 'deferred'  # Durable before finite network work.
            assert receipt.error_code == 'TURN_NOT_BOUND'
        return [manifest]
    async def release(*args, **kwargs):
        raise AssertionError('recovered receipt must not be released')
    monkeypatch.setattr(transport, 'claim_events', claims)
    monkeypatch.setattr(transport, 'resolve_events', resolve, raising=False)
    monkeypatch.setattr(transport, 'release_event', release)
    assert await consume_once(make_chat(), maker, limit=1) == 1
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert (turn.generation_job_id, turn.generation_attempt, turn.status) == ('job-1', 1, 'completed')
        assert len(list(await db.scalars(select(ChatStreamTurn)))) == 1
        assert len(list(await db.scalars(select(ChattingHistory)))) == 3
        receipt = await db.get(ChatRunEventReceipt, payload['eventId'])
        assert receipt.state == 'applied' and receipt.ack_pending
        assert receipt.claim_token == claim.claim_token


@pytest.mark.parametrize('field,value', [('ownerId','99'), ('clientMessageId','other'),
    ('runId','other'), ('kind','OPENING'), ('turnNo',9), ('executionMode','invalid')])
async def test_wrong_manifest_leaves_original_pending_turn_untouched(maker, field, value):
    from app.services.conversation.run_event_recovery import recover_event
    turn_id, payload, manifest = await lost_acceptance(maker)
    manifest[field] = value
    assert not await recover_event(maker, transport.RunEventV1.parse(payload), manifest)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert (turn.generation_job_id, turn.generation_attempt, turn.status) == (None, 0, 'pending')
        assert not list(await db.scalars(select(ChattingHistory)))

async def test_recovery_rolls_back_binding_if_history_insert_fails(maker, monkeypatch):
    from app.services.conversation import run_event_application as application
    from app.services.conversation.run_event_recovery import recover_event
    turn_id, payload, manifest = await lost_acceptance(maker)
    async def fail(*args, **kwargs):
        raise RuntimeError('database insert failed')
    monkeypatch.setattr(application, '_insert_output_ready_history', fail)
    with pytest.raises(RuntimeError, match='database insert failed'):
        await recover_event(maker, transport.RunEventV1.parse(payload), manifest)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert (turn.generation_job_id, turn.generation_attempt, turn.status) == (None, 0, 'pending')
        assert not list(await db.scalars(select(ChattingHistory)))
        assert await db.get(ChatRunEventReceipt, payload['eventId']) is None


async def test_only_previously_submitted_retry_can_recover_next_attempt(maker):
    from tests.test_run_event_application import signed
    from app.services.conversation.run_event_recovery import recover_event
    turn_id, payload, manifest = await lost_acceptance(maker)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.generation_job_id = 'job-1'
        turn.generation_attempt = 1
        turn.execution_mode = 'inline'
        turn.status = 'failed'
        turn.failure_code = 'PROVIDER_FAILURE'
        turn.failure_retryable = True
        turn.terminal_event_id = 3
        await db.commit()
    payload['attempt'] = 2
    payload['canonicalResultRef']['attempt'] = 2
    manifest['attempt'] = 2
    event = transport.RunEventV1.parse(signed(payload))
    assert not await recover_event(maker, event, manifest)
    async with maker() as db:
        (await db.get(ChatStreamTurn, turn_id)).status = 'pending'
        await db.commit()
    assert await recover_event(maker, event, manifest)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert (turn.status, turn.generation_attempt, turn.execution_mode) == ('completed', 2, 'worker')


@pytest.mark.parametrize('mutation', ['owner', 'count', 'mode', 'turn', 'extra', 'boolean'])
async def test_manifest_transport_rejects_mismatched_or_unbounded_reply(maker, monkeypatch, mutation):
    _, payload, manifest = await lost_acceptance(maker)
    event = transport.RunEventV1.parse(payload)
    if mutation == 'owner':
        manifest['ownerId'] = 'wrong'
    elif mutation == 'mode':
        manifest['executionMode'] = 'another'
    elif mutation == 'turn':
        manifest['turnNo'] = 4
    elif mutation == 'extra':
        manifest['dialogue'] = 'private'
    elif mutation == 'boolean':
        manifest['attempt'] = True
    async def request(chat, path, body, *, max_bytes):
        assert path == '/internal/run-events:resolve'
        assert max_bytes == 64 * 1024
        assert 'clientMessageId' not in body['references'][0]
        return {'manifests': [] if mutation == 'count' else [manifest]}
    monkeypatch.setattr(transport, '_request', request)
    with pytest.raises(transport.RunEventTransportError):
        await transport.resolve_events(make_chat(), [event])

async def test_failed_uncommitted_receipt_recovers_identity_without_history(maker):
    from tests.test_run_event_application import signed
    from app.services.conversation.run_event_recovery import recover_event
    turn_id, payload, manifest = await lost_acceptance(maker)
    payload.update(outcome='FAILED', errorCode='PROVIDER_FAILURE', retryable=True,
        committedTurnNo=None, canonicalResultRef=None, segmentCount=0)
    assert await recover_event(maker, transport.RunEventV1.parse(signed(payload)), manifest)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert (turn.status, turn.generation_attempt, turn.committed_turn_no) == ('failed', 1, None)
        assert turn.failure_retryable is True
        assert not list(await db.scalars(select(ChattingHistory)))
