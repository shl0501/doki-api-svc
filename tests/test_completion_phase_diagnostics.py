import asyncio
import json
from contextlib import asynccontextmanager

import pytest
from tests.chat_clients import make_chat


def diag():
    from app.services.conversation import completion_phase_diagnostics
    return completion_phase_diagnostics


async def test_a_rejection_before_the_work_starts_records_loop_and_actual_backoff(monkeypatch):
    """The gauge that replaced the execution permit cannot reject in production.

    What is under test is the loop's handling of a rejection that arrives before
    any work begins, so the rejection is injected here rather than produced.
    """
    from app.services.conversation import finalization_lifecycle as consumer, finalization_worker as worker
    from app.services.common.capacity import CapacityExceeded
    d = diag()
    class Rejecting:
        active = waiting = 0

        @asynccontextmanager
        async def running(self):
            raise CapacityExceeded('private')
            yield
    monkeypatch.setattr(worker, 'completion_in_flight', Rejecting())
    monkeypatch.setattr(worker, '_worker_for', lambda _: None)
    async def stop(seconds):
        assert seconds == .25
        raise asyncio.CancelledError
    monkeypatch.setattr(consumer.asyncio, 'sleep', stop)
    before = d.snapshot()['counters'].get('permit.rejected', {}).get('events', 0)
    with pytest.raises(asyncio.CancelledError):
        await consumer.consume_completions(make_chat(), None, poll_seconds=.25)
    snap = d.snapshot()
    assert snap['counters']['permit.rejected']['events'] == before + 1
    assert snap['counters']['loop.rejected']['events'] >= 1
    assert snap['recent'][-1]['phase'] == 'backoff'
    assert snap['recent'][-1]['scheduled_ms'] == 250
    assert snap['recent'][-1]['trigger_outcome'] == 'rejected'


def test_hold_wait_backoff_are_separate_and_bounded(monkeypatch):
    d = diag()
    clock = [1.0]
    monkeypatch.setattr(d.time, 'monotonic', lambda: clock[0])
    with d.backoff(.25, trigger_outcome='rejected'):
        clock[0] += .4
    row = d.snapshot()['recent'][-1]
    assert row['scheduled_ms'] == 250 and row['duration_ms'] == pytest.approx(400)
    for _ in range(100):
        with d.phase('apply'):
            pass
    assert len(d.snapshot()['recent']) == 64
    assert len(d.snapshot()['counters']) <= len(d.PHASES) * len(d.OUTCOMES)
    with pytest.raises(ValueError):
        with d.phase('private-run-id'):
            pass
    assert 'private-run-id' not in json.dumps(d.snapshot())


async def test_handled_exception_does_not_label_later_timeout():
    d = diag()
    with pytest.raises(TimeoutError):
        with d.loop_trace():
            try:
                with d.phase('apply'):
                    raise ValueError('private')
            except ValueError:
                pass
            async with asyncio.timeout(0):
                await asyncio.sleep(1)
    assert d.snapshot()['recent'][-1]['interrupted_phase'] is None
    assert d._trace.get() is None


@pytest.mark.parametrize('where', ['ack_batch', 'remote_claim'])
async def test_independent_loop_failures_keep_phase_and_backoff(monkeypatch, where):
    from types import SimpleNamespace
    from app.services.conversation import finalization_lifecycle as c, finalization_worker as w
    d = diag(); calls = []
    monkeypatch.setattr(w, '_worker_for', lambda _: None)
    error = ValueError('private')
    async def ack(chat, _):
        calls.append('ack_batch')
        if where == 'ack_batch': raise error
    async def claim(chat, **kw):
        calls.append('remote_claim')
        assert kw == {'limit':20}
        raise error
    async def pending(*args, **kwargs):
        return ()
    async def claim_due(*args, **kwargs):
        return ()
    @asynccontextmanager
    async def session(_):
        async def scalar(query): calls.append('pending_lookup'); return 'pending'
        async def commit(): pass
        yield SimpleNamespace(scalar=scalar, commit=commit)
    async def stop(seconds):
        calls.append('backoff')
        assert seconds == .25
        raise asyncio.CancelledError
    monkeypatch.setattr(c, 'flush_acknowledgements', ack)
    monkeypatch.setattr(c, 'pending_completions', pending)
    monkeypatch.setattr(c, 'claim_due_completions', claim_due)
    monkeypatch.setattr(c.transport, 'claim_completions', claim)
    monkeypatch.setattr(w, '_session', session)
    monkeypatch.setattr(c.asyncio, 'sleep', stop)
    consume = c.consume_completion_acks if where == 'ack_batch' else c.consume_completions
    with pytest.raises(asyncio.CancelledError): await consume(make_chat(), None, poll_seconds=.25)
    assert calls == (['ack_batch','backoff'] if where == 'ack_batch' else ['pending_lookup','remote_claim','backoff'])
    assert w.completion_in_flight.active == 0 and w.completion_in_flight.waiting == 0
    rows = d.snapshot()['recent']
    loop = next(r for r in reversed(rows) if r['phase']=='loop')
    assert loop['outcome']=='error' and loop['interrupted_phase']==where
    assert rows[-1]['trigger_outcome']=='error'


async def test_permit_hold_includes_exit_and_is_not_acquisition_wait(monkeypatch):
    d = diag(); clock = [0.0]
    monkeypatch.setattr(d.time, 'monotonic', lambda: clock[0])
    @asynccontextmanager
    async def permit():
        clock[0] += .2
        try: yield
        finally: clock[0] += .1
    async with d.permit(permit()): clock[0] += .3
    rows = d.snapshot()['recent'][-3:]
    assert rows[1]['duration_kind']=='wait' and rows[1]['duration_ms']==pytest.approx(200)
    assert rows[2]['duration_kind']=='hold' and rows[2]['duration_ms']==pytest.approx(400)


@pytest.mark.parametrize('error,outcome', [(ValueError('private'),'error'),(TimeoutError('private'),'timeout'),(asyncio.CancelledError(),'cancelled')])
def test_phase_exception_identity_and_trace_cleanup(error,outcome):
    d=diag()
    with pytest.raises(type(error)) as caught:
        with d.loop_trace():
            with d.phase('apply'): raise error
    assert caught.value is error
    row=d.snapshot()['recent'][-1]
    assert row['outcome']==outcome and row['interrupted_phase']=='apply'
    assert d._trace.get() is None and 'private' not in json.dumps(d.snapshot())


async def test_real_timeout_translation_preserves_interrupted_apply():
    d=diag()
    with pytest.raises(TimeoutError):
        with d.loop_trace():
            async with asyncio.timeout(0):
                with d.phase('apply'): await asyncio.sleep(1)
    assert d.snapshot()['recent'][-1]['interrupted_phase']=='apply'
    assert d.snapshot()['recent'][-1]['outcome']=='timeout'

async def test_concurrent_traces_do_not_cross_label():
    d = diag(); d._recent.clear()
    entered = asyncio.Event()
    async def first():
        with pytest.raises(ValueError):
            with d.loop_trace():
                with d.phase('apply'):
                    entered.set()
                    await asyncio.sleep(0)
                    raise ValueError()
        assert d._trace.get() is None
    async def second():
        await entered.wait()
        with pytest.raises(TimeoutError):
            with d.loop_trace():
                with d.phase('remote_claim'): raise TimeoutError()
        assert d._trace.get() is None
    await asyncio.gather(first(), second())
    assert {(r['outcome'], r['interrupted_phase']) for r in d.snapshot()['recent'] if r['phase']=='loop'} == {('error','apply'), ('timeout','remote_claim')}

async def test_handled_child_then_outer_timeout_labels_outer():
    d = diag()
    with pytest.raises(TimeoutError):
        with d.loop_trace():
            async with asyncio.timeout(0):
                with d.phase('ack_batch'):
                    try:
                        with d.phase('release'): raise ValueError()
                    except ValueError: pass
                    await asyncio.sleep(1)
    assert d.snapshot()['recent'][-1]['interrupted_phase'] == 'ack_batch'

def test_backoff_trigger_totals_survive_recent_eviction_and_saturation(monkeypatch):
    d = diag()
    d._counters.clear()
    monkeypatch.setattr(d, '_LIMIT', 2)
    for _ in range(70):
        with d.backoff(.25, trigger_outcome='rejected'): pass
    snap = d.snapshot()
    counter = snap['counters']['backoff.completed']
    assert counter['saturated'] is True
    assert counter['triggers']['rejected']['events'] == 2
    assert counter['triggers']['rejected']['saturated'] is True
    assert counter['triggers']['rejected']['scheduled_ms_total'] == 17500
    counter['triggers']['rejected']['events'] = 999
    assert d.snapshot()['counters']['backoff.completed']['triggers']['rejected']['events'] == 2
