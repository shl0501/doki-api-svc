import asyncio
import gc
import weakref

import pytest

from app.services.chat_stream.relay_observer import RelayBudget, RelayLimits, RelayObserver


async def frames(*items):
    for item in items:
        yield item
        await asyncio.sleep(0)


async def test_ordered_eof_releases_all_accounting():
    budget = RelayBudget(100)
    relay = RelayObserver(RelayLimits(), budget)
    sent = []

    async def send(data):
        sent.append(data)

    assert await relay.run(frames(b'accepted', b'draft', b'terminal'), send) == 'eof'
    assert sent == [b'accepted', b'draft', b'terminal']
    assert budget.retained_bytes == 0


@pytest.mark.parametrize('limits,cap,reason', [
    (RelayLimits(max_frames=2), 100, 'frame_capacity'),
    (RelayLimits(max_bytes=2), 100, 'byte_capacity'),
    (RelayLimits(), 2, 'process_byte_capacity'),
    (RelayLimits(send_timeout_seconds=0.02), 100, 'send_timeout'),
    (RelayLimits(max_age_seconds=0.02), 100, 'frame_age'),
])
async def test_blocked_send_detaches_and_closes_source(limits, cap, reason):
    budget = RelayBudget(cap)
    relay = RelayObserver(limits, budget)
    closed = asyncio.Event()
    entered = asyncio.Event()

    async def source():
        try:
            yield b'x'
            await entered.wait()
            if reason.endswith('capacity'):
                for _ in range(10):
                    yield b'x'
            await asyncio.Event().wait()
        finally:
            closed.set()

    async def send(data):
        entered.set()
        await asyncio.Event().wait()

    assert await asyncio.wait_for(relay.run(source(), send), 1) == reason
    assert closed.is_set()
    assert budget.retained_bytes == 0


async def test_cancel_drains_both_tasks_and_releases_payload_references():
    budget = RelayBudget(100)
    relay = RelayObserver(RelayLimits(), budget)
    entered = asyncio.Event()
    closed = asyncio.Event()

    class Source:
        def __aiter__(self):
            return self
        async def __anext__(self):
            return b'x'
        async def aclose(self):
            closed.set()

    source = Source()
    reference = weakref.ref(source)

    async def send(data):
        entered.set()
        await asyncio.Event().wait()

    # Block source after its first item to exercise cancellation, not overflow.
    async def one():
        try:
            yield b'x'
            await asyncio.Event().wait()
        finally:
            await source.aclose()
    task = asyncio.create_task(relay.run(one(), send))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed.is_set()
    assert budget.retained_bytes == 0
    del task, source
    gc.collect()
    assert reference() is None
    assert not [t for t in asyncio.all_tasks() if t.get_name().startswith('relay-')]


async def test_source_exception_is_propagated_after_writer_cleanup():
    budget = RelayBudget(100)
    relay = RelayObserver(RelayLimits(), budget)
    entered = asyncio.Event()

    async def source():
        yield b'x'
        await entered.wait()
        raise ValueError('source failed')

    async def send(data):
        entered.set()
        await asyncio.Event().wait()

    with pytest.raises(ValueError, match='source failed'):
        await relay.run(source(), send)
    assert budget.retained_bytes == 0
    assert not [t for t in asyncio.all_tasks() if t.get_name().startswith('relay-')]


async def test_shared_budget_counts_inflight_frame_across_observers():
    budget = RelayBudget(1)
    first = RelayObserver(RelayLimits(), budget)
    entered = asyncio.Event()

    async def hold(data):
        entered.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(first.run(frames(b'x'), hold))
    await entered.wait()
    second = RelayObserver(RelayLimits(), budget)
    assert await second.run(frames(b'y'), hold) == 'process_byte_capacity'
    assert budget.retained_bytes == 1
    await first.close('disconnect')
    assert await task == 'disconnect'
    assert budget.retained_bytes == 0


async def test_response_flag_preserves_legacy_and_enabled_slow_send_releases_lease():
    from app.services.chat_stream.capacity import StreamCapacity
    from app.services.chat_stream.upstream import ManagedStreamingResponse

    legacy = StreamCapacity(1)
    lease = await legacy.acquire()
    assert lease.relay_observer() is None
    await lease.aclose()
    capacity = StreamCapacity(1, relay_limits=RelayLimits(send_timeout_seconds=0.01))
    lease = await capacity.acquire()
    observer = lease.relay_observer()
    response = ManagedStreamingResponse(
        frames(b'accepted', b'terminal'), relay_observer=observer,
        close_callbacks=[lease.aclose],
    )
    bodies = []

    async def send(message):
        if message['type'] == 'http.response.body' and message.get('body'):
            bodies.append(message['body'])
            await asyncio.Event().wait()

    async def receive():
        await asyncio.Event().wait()

    await asyncio.wait_for(response({'type': 'http', 'asgi': {'spec_version': '2.4'}}, receive, send), 1)
    assert bodies == [b'accepted']
    assert observer.reason == 'send_timeout'
    assert capacity.request_owners == 0


async def test_asgi_disconnect_drains_observer_with_level_cancellation():
    from app.services.chat_stream.capacity import StreamCapacity
    from app.services.chat_stream.upstream import ManagedStreamingResponse

    capacity = StreamCapacity(1, relay_limits=RelayLimits())
    lease = await capacity.acquire()
    entered = asyncio.Event()
    closed = asyncio.Event()

    async def source():
        try:
            yield b'accepted'
            await asyncio.Event().wait()
        finally:
            closed.set()

    async def send(message):
        if message.get('body'):
            entered.set()
            await asyncio.Event().wait()

    async def receive():
        await entered.wait()
        return {'type': 'http.disconnect'}

    response = ManagedStreamingResponse(source(), relay_observer=lease.relay_observer(),
                                         close_callbacks=[lease.aclose])
    await asyncio.wait_for(response({'type': 'http', 'asgi': {'spec_version': '2.0'}}, receive, send), 1)
    assert closed.is_set()
    assert capacity.request_owners == 0
    assert not [t for t in asyncio.all_tasks() if t.get_name().startswith('relay-')]


async def test_socket_error_closes_upstream_and_releases_budget():
    budget = RelayBudget(100)
    closed = asyncio.Event()

    async def source():
        try:
            yield b'accepted'
            await asyncio.Event().wait()
        finally:
            closed.set()

    async def send(data):
        raise OSError('disconnected')

    with pytest.raises(OSError):
        await RelayObserver(RelayLimits(), budget).run(source(), send)
    assert closed.is_set()
    assert budget.retained_bytes == 0


async def test_close_waits_for_iterator_cleanup_not_only_child_tasks():
    entered = asyncio.Event()
    closing = asyncio.Event()
    allow_close = asyncio.Event()
    budget = RelayBudget(100)
    observer = RelayObserver(RelayLimits(), budget)

    class Source:
        async def __anext__(self):
            await asyncio.Event().wait()
        def __aiter__(self):
            entered.set()
            return self
        async def aclose(self):
            closing.set()
            await allow_close.wait()

    async def send(data):
        pass

    run = asyncio.create_task(observer.run(Source(), send))
    await entered.wait()
    close = asyncio.create_task(observer.close('disconnect'))
    try:
        await closing.wait()
        assert not close.done()
    finally:
        allow_close.set()
        await asyncio.gather(run, close)
    assert budget.retained_bytes == 0
