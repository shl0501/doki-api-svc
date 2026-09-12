import asyncio
import json
from contextlib import asynccontextmanager

import pytest


def diagnostics():
    from app.services.conversation import receipt_diagnostics
    return receipt_diagnostics


@pytest.mark.parametrize('error,outcome', [(ValueError('secret-payload'), 'error'),
    (TimeoutError('secret-payload'), 'timeout'), (asyncio.CancelledError(), 'cancelled')])
def test_phase_preserves_exception_and_records_no_payload(error, outcome):
    d = diagnostics()
    with pytest.raises(type(error)) as caught:
        with d.phase('apply'):
            raise error
    assert caught.value is error
    record = d.snapshot()['recent'][-1]
    assert record['phase'] == 'apply' and record['outcome'] == outcome
    assert 'secret-payload' not in json.dumps(d.snapshot())


async def test_timeout_identifies_interrupted_leaf_phase():
    d = diagnostics()
    with pytest.raises(TimeoutError):
        with d.loop_trace():
            async with asyncio.timeout(0):
                with d.phase('claim'):
                    await asyncio.sleep(1)
    assert d.snapshot()['recent'][-1]['interrupted_phase'] == 'claim'
    assert d.snapshot()['recent'][-1]['outcome'] == 'timeout'


async def test_permit_rejection_does_not_run_body():
    from app.services.common.capacity import CapacityExceeded
    d = diagnostics()
    @asynccontextmanager
    async def rejected():
        raise CapacityExceeded('secret-payload')
        yield
    with pytest.raises(CapacityExceeded):
        async with d.permit(rejected()):
            pytest.fail('permit body ran')
    assert d.snapshot()['recent'][-1]['outcome'] == 'rejected'


def test_fixed_bounded_records_counts_and_unknown_label_rejection():
    d = diagnostics()
    for _ in range(100):
        with d.phase('ack') as measurement:
            measurement.count = 20
    result = d.snapshot()
    assert len(result['recent']) == 64
    assert result['recent'][-1]['count'] == 20
    assert len(result['counters']) <= len(d.PHASES) * len(d.OUTCOMES)
    with pytest.raises(ValueError):
        with d.phase('private-identity'):
            pass


@pytest.mark.parametrize('failure', [ValueError('private'), TimeoutError('private')])
async def test_ack_worker_keeps_error_retry_and_cancellation_behavior(monkeypatch, failure):
    from app.services.conversation import run_event_consumer as consumer
    from app.services.conversation import finalization_worker as worker
    from app.services.common.capacity import BoundedBudget
    d = diagnostics()
    budget = BoundedBudget(1, max_waiters=0, wait_seconds=.1)
    monkeypatch.setattr(worker, 'execution_budget', lambda: budget)
    async def broken_ack(_):
        raise failure
    async def stop(_):
        raise asyncio.CancelledError
    monkeypatch.setattr(consumer, 'flush_event_acks', broken_ack)
    monkeypatch.setattr(consumer.asyncio, 'sleep', stop)
    with pytest.raises(asyncio.CancelledError):
        await consumer.consume_event_acks(None, poll_seconds=.25)
    assert budget.active == 0 and budget.waiting == 0
    record = d.snapshot()['recent'][-1]
    assert record['phase'] == 'loop'
    assert record['outcome'] == ('timeout' if isinstance(failure, TimeoutError) else 'error')
    assert record['interrupted_phase'] == 'ack_batch'


async def test_ack_worker_cancellation_releases_permit_and_propagates(monkeypatch):
    from app.services.conversation import run_event_consumer as consumer
    from app.services.conversation import finalization_worker as worker
    from app.services.common.capacity import BoundedBudget
    d = diagnostics()
    budget = BoundedBudget(1, max_waiters=0, wait_seconds=.1)
    monkeypatch.setattr(worker, 'execution_budget', lambda: budget)
    error = asyncio.CancelledError()
    async def cancelled(_):
        raise error
    monkeypatch.setattr(consumer, 'flush_event_acks', cancelled)
    with pytest.raises(asyncio.CancelledError) as caught:
        await consumer.consume_event_acks(None, poll_seconds=.25)
    assert caught.value is error and budget.active == 0
    assert d.snapshot()['recent'][-1]['outcome'] == 'cancelled'


async def test_concurrent_loop_trace_isolation_and_reset():
    d = diagnostics()
    async def run(name):
        with pytest.raises(ValueError):
            with d.loop_trace():
                with d.phase(name):
                    await asyncio.sleep(0)
                    raise ValueError('private')
        assert d._trace.get() is None
    await asyncio.gather(run('claim'), run('release'))
    loops = [record for record in d.snapshot()['recent'] if record['phase'] == 'loop'][-2:]
    assert {record['interrupted_phase'] for record in loops} == {'claim', 'release'}


def test_counters_saturate_and_snapshot_does_not_mutate_storage(monkeypatch):
    d = diagnostics()
    monkeypatch.setitem(d._counters, 'ack.completed', {
        'events': 1_000_000, 'items': 1_000_000,
        'duration_ms_total': 1e12, 'duration_ms_max': 0.0})
    with d.phase('ack') as measurement:
        measurement.count = 20
    snap = d.snapshot()
    assert snap['counters']['ack.completed']['events'] == 1_000_000
    assert snap['counters']['ack.completed']['items'] == 1_000_000
    assert snap['counters']['ack.completed']['duration_ms_total'] == 1e12
    snap['counters']['ack.completed']['items'] = 0
    assert d.snapshot()['counters']['ack.completed']['items'] == 1_000_000


async def test_handled_ack_error_does_not_label_later_batch_timeout():
    from app.services.character.chat_svc_events import RunEventTransportError
    d = diagnostics()
    async def failed_ack():
        raise RunEventTransportError('private')
    with pytest.raises(TimeoutError):
        with d.loop_trace():
            async with asyncio.timeout(.001):
                with d.phase('ack_batch'):
                    try:
                        await d.observe('ack', failed_ack())
                    except RunEventTransportError:
                        pass
                    await asyncio.Event().wait()
    record = d.snapshot()['recent'][-1]
    assert record['outcome'] == 'timeout'
    assert record['interrupted_phase'] == 'ack_batch'


async def test_same_nested_cancellation_keeps_leaf_after_timeout_translation():
    d = diagnostics()
    with pytest.raises(TimeoutError):
        with d.loop_trace():
            async with asyncio.timeout(0):
                with d.phase('ack_batch'):
                    await d.observe('ack', asyncio.Event().wait())
    record = d.snapshot()['recent'][-1]
    assert record['outcome'] == 'timeout' and record['interrupted_phase'] == 'ack'
    assert d._trace.get() is None
