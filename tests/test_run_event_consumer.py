from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import select

from app.models import ChattingHistory
from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt
from app.services.character import chat_svc_events as transport
from app.services.conversation.run_event_consumer import consume_once, flush_event_acks
from tests.test_run_event_application import maker, seed_event


async def test_commit_then_lost_ack_retries_only_ack_and_compacts_payload(maker, monkeypatch):
    _, payload = await seed_event(maker)
    claim = transport.ClaimedRunEvent(transport.RunEventV1.parse(payload), str(uuid4()),
                                     datetime.now(UTC) + timedelta(seconds=120))
    async def claims(*, limit):
        return [claim]
    monkeypatch.setattr(transport, 'claim_events', claims)
    assert await consume_once(maker, limit=1) == 1
    acknowledgements = []
    async def lost(reference):
        acknowledgements.append(reference)
        raise transport.RunEventTransportError('ack response lost')
    monkeypatch.setattr(transport, 'ack_event', lost)
    assert await flush_event_acks(maker) == 0
    async with maker() as db:
        row = await db.get(ChatRunEventReceipt, payload['eventId'])
        assert row.ack_pending
        assert row.applied_at
        row.next_due = datetime(1970, 1, 1, tzinfo=UTC)
        await db.commit()
    async def acknowledged(reference):
        acknowledgements.append(reference)
        return True
    monkeypatch.setattr(transport, 'ack_event', acknowledged)
    assert await flush_event_acks(maker) == 1
    assert acknowledgements[0] == acknowledgements[1]
    async with maker() as db:
        row = await db.get(ChatRunEventReceipt, payload['eventId'])
        assert not row.ack_pending
        assert row.payload is None
        assert len(list(await db.scalars(select(ChattingHistory)))) == 3


async def test_reclaim_changes_token_without_repeating_effect(maker, monkeypatch):
    _, payload = await seed_event(maker)
    deadline = datetime.now(UTC) + timedelta(seconds=120)
    claims = [transport.ClaimedRunEvent(transport.RunEventV1.parse(payload), str(uuid4()), deadline)]
    async def claim_events(*, limit):
        return list(claims)
    monkeypatch.setattr(transport, 'claim_events', claim_events)
    await consume_once(maker, limit=1)
    newer = transport.ClaimedRunEvent(claims[0].event, str(uuid4()), deadline + timedelta(seconds=120))
    claims[:] = [newer]
    await consume_once(maker, limit=1)
    async with maker() as db:
        row = await db.get(ChatRunEventReceipt, payload['eventId'])
        assert row.claim_token == newer.claim_token
        assert len(list(await db.scalars(select(ChattingHistory)))) == 3


async def test_old_ack_response_cannot_clear_newer_claim(maker, monkeypatch):
    _, payload = await seed_event(maker)
    first = transport.ClaimedRunEvent(transport.RunEventV1.parse(payload), str(uuid4()),
                                     datetime.now(UTC) + timedelta(seconds=120))
    active = [first]
    async def claim_events(*, limit):
        return list(active)
    monkeypatch.setattr(transport, 'claim_events', claim_events)
    await consume_once(maker, limit=1)
    newer = transport.ClaimedRunEvent(first.event, str(uuid4()), first.claim_deadline + timedelta(seconds=120))
    async def old_ack(reference):
        active[:] = [newer]
        await consume_once(maker, limit=1)
        return True
    monkeypatch.setattr(transport, 'ack_event', old_ack)
    assert await flush_event_acks(maker) == 0
    async with maker() as db:
        row = await db.get(ChatRunEventReceipt, payload['eventId'])
        assert row.ack_pending
        assert row.claim_token == newer.claim_token
        assert row.payload is not None


async def test_defer_is_committed_before_remote_release(maker, monkeypatch):
    from tests.test_run_event_application import signed
    from app.models import ChatStreamTurn
    turn_id, payload = await seed_event(maker)
    payload['attempt'] = 2
    payload['canonicalResultRef']['attempt'] = 2
    claim = transport.ClaimedRunEvent(transport.RunEventV1.parse(signed(payload)), str(uuid4()),
                                     datetime.now(UTC) + timedelta(seconds=120))
    async def claims(*, limit):
        return [claim]
    released = []
    async def release(reference, *, retry_after_seconds):
        async with maker() as db:
            row = await db.get(ChatRunEventReceipt, payload['eventId'])
            assert row.state == 'deferred'
            assert not row.ack_pending
            assert row.next_due is not None
            assert (await db.get(ChatStreamTurn, turn_id)).generation_attempt == 1
            assert not list(await db.scalars(select(ChattingHistory)))
        released.append(reference)
        assert retry_after_seconds == 5
        return True
    monkeypatch.setattr(transport, 'claim_events', claims)
    monkeypatch.setattr(transport, 'release_event', release)
    assert await consume_once(maker, limit=1) == 0
    assert released == [claim.acknowledgement()]
