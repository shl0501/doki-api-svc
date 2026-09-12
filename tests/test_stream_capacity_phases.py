import asyncio
import pytest

from app.services.chat_stream.capacity import StreamCapacity, ChatStreamCapacityExceeded
from app.services.common import command_stages


async def test_preparation_and_destination_caps_preserve_aggregate_ownership():
    capacity = StreamCapacity(4, preparing_limit=2, stream_limit=1)
    first = await capacity.acquire_request()
    second = await capacity.acquire_request()
    with pytest.raises(ChatStreamCapacityExceeded):
        await capacity.acquire_request()
    assert capacity.events[-1].reason == 'preparation_capacity_full'
    stream = await first.promote_to_stream()
    third = await capacity.acquire_request()
    await second.enter_binding_wait()
    with pytest.raises(ChatStreamCapacityExceeded):
        await second.promote_to_stream()
    assert capacity.events[-1].reason == 'stream_capacity_full'
    assert (capacity.request_owners, capacity.preparing_requests, capacity.active_streams, capacity.binding_waiters) == (3, 2, 1, 1)
    await asyncio.gather(stream.aclose(), second.aclose(), third.aclose())
    assert capacity.request_owners == capacity.preparing_requests == capacity.active_streams == capacity.binding_waiters == 0


async def test_concurrent_promotions_take_one_destination_slot_and_keep_failed_owners():
    capacity = StreamCapacity(20, preparing_limit=20, stream_limit=1)
    requests = [await capacity.acquire_request() for _ in range(20)]
    results = await asyncio.gather(*(request.promote_to_stream() for request in requests), return_exceptions=True)
    streams = [result for result in results if not isinstance(result, Exception)]
    assert len(streams) == 1 and capacity.request_owners == 20
    assert capacity.preparing_requests == 19
    assert capacity.rejections['stream_capacity_full'] == 19
    await asyncio.gather(*(request.aclose() for request in requests), *(stream.aclose() for stream in streams))
    assert capacity.request_owners == 0


async def test_direct_acquire_releases_preparation_if_stream_cap_rejects():
    capacity = StreamCapacity(3, preparing_limit=3, stream_limit=1)
    held = await capacity.acquire()
    with pytest.raises(ChatStreamCapacityExceeded):
        await capacity.acquire()
    assert capacity.request_owners == 1 and capacity.preparing_requests == 0
    await held.aclose()


async def test_promotion_rejection_has_public_retryable_503():
    from fastapi import HTTPException
    from app.api.routes import conversation_stream as routes
    capacity = StreamCapacity(2, stream_limit=1)
    active = await capacity.acquire()
    request = await capacity.acquire_request()
    try:
        with pytest.raises(HTTPException) as exc:
            await routes._promote_request_lease(request)
        assert exc.value.status_code == 503
        assert exc.value.detail == {'code': 'CHAT_STREAM_CAPACITY_EXCEEDED', 'retryable': True}
    finally:
        await request.aclose()
        await active.aclose()
    assert capacity.request_owners == 0


async def test_budget_snapshot_reports_live_occupancy_and_cumulative_waits():
    from app.services.common.capacity import BoundedBudget, CapacityExceeded
    budget = BoundedBudget(1, max_waiters=0, wait_seconds=.01)
    async with budget.permit():
        assert budget.snapshot()['active'] == 1
        with pytest.raises(CapacityExceeded):
            async with budget.permit():
                pass
    snapshot = budget.snapshot()
    assert snapshot['active'] == snapshot['waiting'] == 0
    assert snapshot['acquisitions'] == 1
    assert snapshot['rejections'] == {'capacity_queue_full': 1}
    assert snapshot['wait_ms_total'] >= snapshot['wait_ms_max'] >= 0


async def test_exclusive_phase_gauges_partition_owners():
    capacity = StreamCapacity(4)
    preparing = await capacity.acquire_request()
    binding = await capacity.acquire_request()
    active = await capacity.acquire()
    await binding.enter_binding_wait()
    snapshot = capacity.snapshot()
    assert snapshot['preparing_requests'] == 2
    assert snapshot['preparing_without_binding'] == 1
    assert snapshot['request_owners'] == sum(snapshot[key] for key in ('preparing_without_binding', 'binding_waiters', 'active_streams'))
    await asyncio.gather(preparing.aclose(), binding.aclose(), active.aclose())


async def test_a_full_owner_limit_rejects_with_the_existing_error_and_returns_each_slot():
    """Request ownership is unchanged at 100: same refusal, same accounting.

    A finer binding reason must not move a waiting request out of the limit or
    change what a full process answers, so the whole limit is filled here with
    both binding waiters and streams before the refusal is checked.
    """
    capacity = StreamCapacity(100)
    owners = [await capacity.acquire_request() for _ in range(100)]
    for owner in owners[:40]:
        await owner.enter_binding_wait()
    streams = [await owner.promote_to_stream() for owner in owners[40:60]]
    with pytest.raises(ChatStreamCapacityExceeded):
        await capacity.acquire_request()
    assert capacity.rejections['request_owner_capacity_full'] == 1
    assert capacity.events[-1].reason == 'request_owner_capacity_full'
    assert capacity.events[-1].request_owners == 100
    assert capacity.events[-1].binding_waiters == 40
    assert capacity.events[-1].active_streams == 20

    # One cancelled binding owner and one completed stream return exactly one each.
    await owners[0].aclose()
    assert (capacity.request_owners, capacity.binding_waiters) == (99, 39)
    await streams[0].aclose()
    assert (capacity.request_owners, capacity.active_streams) == (98, 19)
    replacements = [await capacity.acquire_request() for _ in range(2)]
    assert capacity.request_owners == 100
    with pytest.raises(ChatStreamCapacityExceeded):
        await capacity.acquire_request()

    await asyncio.gather(
        *(lease.aclose() for lease in replacements),
        *(lease.aclose() for lease in owners[1:]),
        *(lease.aclose() for lease in streams[1:]),
    )
    assert capacity.request_owners == capacity.binding_waiters == capacity.active_streams == 0


async def test_a_binding_waiter_is_never_counted_or_promoted_as_a_stream():
    """Waiting to be bound is not upstream progress and buys no stream slot."""
    capacity = StreamCapacity(2, stream_limit=1)
    waiting = await capacity.acquire_request()
    await waiting.enter_binding_wait()
    active = await capacity.acquire()
    assert (capacity.active_streams, capacity.binding_waiters) == (1, 1)
    with pytest.raises(ChatStreamCapacityExceeded):
        await waiting.promote_to_stream()
    # The refusal changed nothing: still one waiter, still inside the owner limit.
    assert (capacity.request_owners, capacity.binding_waiters, capacity.active_streams) == (2, 1, 1)
    await asyncio.gather(waiting.aclose(), active.aclose())
    assert capacity.request_owners == 0


async def test_the_owner_full_refusal_has_one_internal_reason_and_one_public_error():
    """The 503 the caller sees and the reason the report counts must agree."""
    from fastapi import HTTPException
    from types import SimpleNamespace
    from app.api.routes import conversation_stream as routes

    command_stages.reset()
    capacity = StreamCapacity(1)
    held = await capacity.acquire_request()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(chat_stream_capacity=capacity)))
    try:
        with pytest.raises(HTTPException) as exc:
            await routes._acquire_request_lease(request)
        assert exc.value.status_code == 503
        assert exc.value.detail == {'code': 'CHAT_STREAM_CAPACITY_EXCEEDED', 'retryable': True}
        assert exc.value.headers['Retry-After'] == '1'
    finally:
        await held.aclose()
    refusals = [
        row for row in command_stages.drain()
        if row['event'] == 'command_stage_rejection'
    ]
    assert [(row['segment'], row['reason']) for row in refusals] == [
        ('preparation', 'request_owner_capacity_full')
    ]
    command_stages.reset()
