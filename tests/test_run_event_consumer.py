import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import event, select

from app.models import ChattingHistory
from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt
from app.services.character import chat_svc_events as transport
from app.services.common import worker_timing as timing
from app.services.conversation import finalization as f
from app.services.conversation.run_event_consumer import consume_once, flush_event_acks
from tests.test_run_event_application import maker, seed_event
from tests.chat_clients import make_chat


async def test_receive_loop_never_flushes_ack_requests(maker, monkeypatch):
    from app.config import get_settings
    from app.services.conversation import run_event_consumer as consumer

    monkeypatch.setattr(get_settings(), 'chat_run_events_enabled', True)
    phases = []

    async def forbidden_ack(*args, **kwargs):
        phases.append('ack')
        raise asyncio.CancelledError

    async def claim(chat, *, limit):
        phases.append('receive')
        raise asyncio.CancelledError

    monkeypatch.setattr(consumer, 'flush_event_acks', forbidden_ack)
    monkeypatch.setattr(transport, 'claim_events', claim)
    with pytest.raises(asyncio.CancelledError):
        await consumer.consume_events(make_chat(), maker, poll_seconds=.01)
    assert phases == ['receive']


async def applied_claims(maker, monkeypatch):
    from tests.test_run_state_projection import state_event

    _, payload = await seed_event(maker)
    deadline = datetime.now(UTC) + timedelta(seconds=120)
    claims = [transport.ClaimedRunEvent(value, str(uuid4()), deadline) for value in (
        transport.RunEventV1.parse(payload), state_event(payload, used=1),
    )]
    references = [claim.acknowledgement() for claim in claims]

    async def receive(chat, *, limit):
        return list(claims)

    monkeypatch.setattr(transport, 'claim_events', receive)
    assert await consume_once(make_chat(), maker) == 2
    return references


async def test_batch_ack_commits_only_proven_refs_in_one_transaction(maker, monkeypatch):
    references = await applied_claims(maker, monkeypatch)
    commits, checkouts = [], []
    engine = maker.kw['bind'].sync_engine
    event.listen(engine, 'commit', lambda conn: commits.append(True))
    event.listen(engine, 'checkout', lambda *args: checkouts.append(True))
    event.listen(engine, 'checkin', lambda *args: checkouts.pop())
    requests = []

    async def request(chat, path, body):
        assert not checkouts, 'ACK network request holds a DB connection'
        assert path == '/internal/run-events:ackBatch'
        assert body == {'acks': references}
        async with maker() as db:
            rows = list(await db.scalars(select(ChatRunEventReceipt)))
            assert all(row.state == 'applied' and row.applied_at for row in rows)
            assert len(list(await db.scalars(select(ChattingHistory)))) == 3
        requests.append(body)
        return {'acknowledged': [references[0]['eventId']]}

    monkeypatch.setattr(transport, '_request', request)
    assert await flush_event_acks(make_chat(), maker) == 1
    assert len(requests) == len(commits) == 1
    async with maker() as db:
        confirmed = await db.get(ChatRunEventReceipt, references[0]['eventId'])
        pending = await db.get(ChatRunEventReceipt, references[1]['eventId'])
        assert not confirmed.ack_pending and confirmed.payload is None
        assert pending.ack_pending and pending.payload is not None
        assert pending.claim_token == references[1]['claimToken']
        assert pending.next_due > pending.applied_at


async def test_batch_ack_commit_failure_keeps_entire_batch_retryable(maker, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession

    references = await applied_claims(maker, monkeypatch)

    async def request(chat, path, body):
        assert path == '/internal/run-events:ackBatch'
        return {'acknowledged': [reference['eventId'] for reference in references]}

    async def failed_commit(db):
        raise RuntimeError('injected ACK commit failure')

    monkeypatch.setattr(transport, '_request', request)
    with monkeypatch.context() as patch:
        patch.setattr(AsyncSession, 'commit', failed_commit)
        with pytest.raises(RuntimeError, match='injected ACK commit failure'):
            await flush_event_acks(make_chat(), maker)
    async with maker() as db:
        rows = list(await db.scalars(select(ChatRunEventReceipt)))
        assert len(rows) == 2
        assert all(row.ack_pending and row.payload is not None for row in rows)
    assert await flush_event_acks(make_chat(), maker) == 2


async def test_blocked_ack_worker_allows_receive_and_drains_on_cancel(maker, monkeypatch):
    from app.services.conversation import finalization_worker as worker
    from app.services.conversation import run_event_consumer as consumer
    from app.config import get_settings
    from tests.test_run_state_projection import state_event

    assert callable(getattr(consumer, 'consume_event_acks', None))
    await applied_claims(maker, monkeypatch)
    async with maker() as db:
        payload = (await db.get(ChatRunEventReceipt, 'generation:7')).payload
    later = transport.ClaimedRunEvent(state_event(payload, version=3, used=1),
        str(uuid4()), datetime.now(UTC) + timedelta(seconds=120))
    entered, applied = asyncio.Event(), asyncio.Event()
    monkeypatch.setattr(get_settings(), 'chat_run_events_enabled', False)

    async def request(chat, path, body):
        assert path == '/internal/run-events:ackBatch'
        entered.set()
        await asyncio.Event().wait()

    async def receive(chat, *, limit):
        async with maker() as db:
            if await db.get(ChatRunEventReceipt, 'state:3') is not None:
                applied.set()
                raise asyncio.CancelledError
        return [later]

    monkeypatch.setattr(transport, '_request', request)
    monkeypatch.setattr(transport, 'claim_events', receive)
    ack_task = asyncio.create_task(consumer.consume_event_acks(make_chat(), maker, poll_seconds=.01))
    receive_task = None
    try:
        await asyncio.wait_for(entered.wait(), 1)
        receive_task = asyncio.create_task(consumer.consume_events(make_chat(), maker, poll_seconds=.01))
        await asyncio.wait_for(applied.wait(), 1)
        assert not ack_task.done()
    finally:
        tasks = [task for task in (ack_task, receive_task) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    # The ACK loop and the receive loop are separate fixed tasks, so a blocked
    # ACK never held anything the receive loop had to wait for.
    async with maker() as db:
        assert (await db.get(ChatRunEventReceipt, 'generation:7')).ack_pending
        assert (await db.get(ChatRunEventReceipt, 'state:3')).state == 'applied'


async def test_commit_then_lost_ack_retries_only_ack_and_compacts_payload(maker, monkeypatch):
    _, payload = await seed_event(maker)
    claim = transport.ClaimedRunEvent(transport.RunEventV1.parse(payload), str(uuid4()),
                                     datetime.now(UTC) + timedelta(seconds=120))
    async def claims(chat, *, limit):
        return [claim]
    monkeypatch.setattr(transport, 'claim_events', claims)
    assert await consume_once(make_chat(), maker, limit=1) == 1
    acknowledgements = []
    async def lost(chat, references):
        acknowledgements.extend(references)
        raise transport.RunEventTransportError('ack response lost')
    monkeypatch.setattr(transport, 'ack_events', lost)
    assert await flush_event_acks(make_chat(), maker) == 0
    async with maker() as db:
        row = await db.get(ChatRunEventReceipt, payload['eventId'])
        assert row.ack_pending
        assert row.applied_at
        row.next_due = datetime(1970, 1, 1, tzinfo=UTC)
        await db.commit()
    async def acknowledged(chat, references):
        acknowledgements.extend(references)
        return tuple(reference['eventId'] for reference in references)
    monkeypatch.setattr(transport, 'ack_events', acknowledged)
    assert await flush_event_acks(make_chat(), maker) == 1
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
    async def claim_events(chat, *, limit):
        return list(claims)
    monkeypatch.setattr(transport, 'claim_events', claim_events)
    await consume_once(make_chat(), maker, limit=1)
    newer = transport.ClaimedRunEvent(claims[0].event, str(uuid4()), deadline + timedelta(seconds=120))
    claims[:] = [newer]
    await consume_once(make_chat(), maker, limit=1)
    async with maker() as db:
        row = await db.get(ChatRunEventReceipt, payload['eventId'])
        assert row.claim_token == newer.claim_token
        assert len(list(await db.scalars(select(ChattingHistory)))) == 3


async def test_old_ack_response_cannot_clear_newer_claim(maker, monkeypatch):
    _, payload = await seed_event(maker)
    first = transport.ClaimedRunEvent(transport.RunEventV1.parse(payload), str(uuid4()),
                                     datetime.now(UTC) + timedelta(seconds=120))
    active = [first]
    async def claim_events(chat, *, limit):
        return list(active)
    monkeypatch.setattr(transport, 'claim_events', claim_events)
    await consume_once(make_chat(), maker, limit=1)
    newer = transport.ClaimedRunEvent(first.event, str(uuid4()), first.claim_deadline + timedelta(seconds=120))
    async def old_ack(chat, references):
        active[:] = [newer]
        await consume_once(chat, maker, limit=1)
        return tuple(reference['eventId'] for reference in references)
    monkeypatch.setattr(transport, 'ack_events', old_ack)
    assert await flush_event_acks(make_chat(), maker) == 0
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
    payload['committedAt'] = datetime.now(UTC).isoformat().replace('+00:00', 'Z')  # 방금 확정
    claim = transport.ClaimedRunEvent(transport.RunEventV1.parse(signed(payload)), str(uuid4()),
                                     datetime.now(UTC) + timedelta(seconds=120))
    async def claims(chat, *, limit):
        return [claim]
    released = []
    async def release(chat, reference, *, retry_after_seconds):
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
    assert await consume_once(make_chat(), maker, limit=1) == 0
    assert released == [claim.acknowledgement()]


async def test_a_long_deferred_receipt_backs_off_to_the_release_cap(maker, monkeypatch):
    """끝내 묶이지 않는 묵은 영수증이 5초마다 claim·release 를 되풀이하지 않는다(dev 2026-10-26)."""
    from tests.test_run_event_application import signed
    _, payload = await seed_event(maker)
    payload['attempt'] = 2
    payload['canonicalResultRef']['attempt'] = 2
    payload['committedAt'] = (datetime.now(UTC) - timedelta(minutes=30)).isoformat().replace('+00:00', 'Z')
    claim = transport.ClaimedRunEvent(transport.RunEventV1.parse(signed(payload)), str(uuid4()),
                                     datetime.now(UTC) + timedelta(seconds=120))
    async def claims(chat, *, limit):
        return [claim]
    delays = []
    async def release(chat, reference, *, retry_after_seconds):
        delays.append(retry_after_seconds)
        return True
    monkeypatch.setattr(transport, 'claim_events', claims)
    monkeypatch.setattr(transport, 'release_event', release)
    assert await consume_once(make_chat(), maker, limit=1) == 0
    assert delays == [timing.RECEIPT_RETRY_MAX_SECONDS]
    async with maker() as db:
        row = await db.get(ChatRunEventReceipt, payload['eventId'])
        assert row.state == 'deferred'
        assert f._utc(row.next_due) - datetime.now(UTC) > timedelta(seconds=timing.RECEIPT_RETRY_SECONDS)


def _claim_of(payload):
    from tests.test_run_event_application import signed
    return transport.ClaimedRunEvent(transport.RunEventV1.parse(signed(payload)), str(uuid4()),
                                     datetime.now(UTC) + timedelta(seconds=120))


async def _consume_and_ack(maker, monkeypatch, claim):
    """claim 하나를 소비하고 ACK 루프를 한 번 돌린다. (release 호출, ACK 로 보낸 참조)를 돌려준다."""
    async def claims(chat, *, limit):
        return [claim]
    released, acked = [], []
    async def release(chat, reference, *, retry_after_seconds):
        released.append(reference)
        return True
    async def ack(chat, references):
        acked.extend(references)
        return tuple(reference['eventId'] for reference in references)
    monkeypatch.setattr(transport, 'claim_events', claims)
    monkeypatch.setattr(transport, 'release_event', release)
    monkeypatch.setattr(transport, 'ack_events', ack)
    assert await consume_once(make_chat(), maker, limit=1) == 0
    await flush_event_acks(make_chat(), maker)
    return released, acked


async def test_a_receipt_that_waited_past_the_limit_ends_with_an_ack(maker, monkeypatch):
    """묶일 곳이 끝내 생기지 않는 영수증은 기다릴 나이를 넘기면 끝난다(dev 2026-12-02, 316건이 60초마다 돌았다)."""
    _, payload = await seed_event(maker)
    payload['attempt'] = 2
    payload['canonicalResultRef']['attempt'] = 2
    age = timedelta(seconds=timing.RECEIPT_GIVE_UP_SECONDS + 60)
    payload['committedAt'] = (datetime.now(UTC) - age).isoformat().replace('+00:00', 'Z')
    claim = _claim_of(payload)
    released, acked = await _consume_and_ack(maker, monkeypatch, claim)
    assert released == []
    assert [reference['claimToken'] for reference in acked] == [claim.claim_token]
    async with maker() as db:
        row = await db.get(ChatRunEventReceipt, payload['eventId'])
        assert (row.state, row.error_code) == ('quarantined', 'ATTEMPT_NOT_BOUND')
        assert not row.ack_pending
        assert row.payload is None
        assert not list(await db.scalars(select(ChattingHistory)))


async def test_a_quarantined_event_ends_with_an_ack(maker, monkeypatch):
    """쓸 수 없다고 판정한 이벤트를 알리지 않으면 임대가 풀릴 때마다 다시 온다(dev 2026-12-02, 55건)."""
    _, payload = await seed_event(maker)
    payload['segmentCount'] = 0  # READY 인데 대사가 없다 — SEGMENT_COUNT_INVALID
    payload['committedAt'] = datetime.now(UTC).isoformat().replace('+00:00', 'Z')
    claim = _claim_of(payload)
    released, acked = await _consume_and_ack(maker, monkeypatch, claim)
    assert released == []
    assert [reference['eventId'] for reference in acked] == [payload['eventId']]
    async with maker() as db:
        row = await db.get(ChatRunEventReceipt, payload['eventId'])
        assert (row.state, row.error_code) == ('quarantined', 'SEGMENT_COUNT_INVALID')
        assert not row.ack_pending
        assert not list(await db.scalars(select(ChattingHistory)))


async def test_a_quarantined_ack_that_is_not_proven_stays_pending(maker, monkeypatch):
    _, payload = await seed_event(maker)
    payload['segmentCount'] = 0
    claim = _claim_of(payload)
    async def claims(chat, *, limit):
        return [claim]
    async def unproven(chat, references):
        return ()
    monkeypatch.setattr(transport, 'claim_events', claims)
    monkeypatch.setattr(transport, 'ack_events', unproven)
    assert await consume_once(make_chat(), maker, limit=1) == 0
    assert await flush_event_acks(make_chat(), maker) == 0
    async with maker() as db:
        row = await db.get(ChatRunEventReceipt, payload['eventId'])
        assert row.state == 'quarantined'
        assert row.ack_pending
        assert row.payload is not None
