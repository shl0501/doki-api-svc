import asyncio

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.services.chat_stream.capacity import (
    ChatStreamCapacityExceeded,
    StreamCapacity,
)


@pytest.mark.asyncio
async def test_capacity_rejects_when_full_and_reuses_released_lease():
    capacity = StreamCapacity(limit=2)
    first = await capacity.acquire()
    second = await capacity.acquire()

    assert capacity.active == 2
    with pytest.raises(ChatStreamCapacityExceeded):
        await capacity.acquire()

    await first.aclose()
    replacement = await capacity.acquire()
    assert capacity.active == 2

    await second.aclose()
    await replacement.aclose()
    assert capacity.active == 0


@pytest.mark.asyncio
async def test_lease_close_is_idempotent():
    capacity = StreamCapacity(limit=1)
    lease = await capacity.acquire()

    await asyncio.gather(lease.aclose(), lease.aclose(), lease.aclose())

    assert capacity.active == 0


@pytest.mark.asyncio
async def test_one_hundred_concurrent_holders_release_all_capacity():
    capacity = StreamCapacity(limit=100)
    held = asyncio.Queue()
    release = asyncio.Event()

    async def holder():
        lease = await capacity.acquire()
        await held.put(lease)
        await release.wait()
        await lease.aclose()

    tasks = [asyncio.create_task(holder()) for _ in range(100)]
    while held.qsize() < 100:
        await asyncio.sleep(0)

    assert capacity.active == 100
    release.set()
    await asyncio.gather(*tasks)

    assert capacity.active == 0


@pytest.mark.asyncio
async def test_binding_wait_is_bounded_without_spending_stream_capacity():
    """Removing the binding phase or counting it as a stream breaks this."""
    capacity = StreamCapacity(limit=4, binding_wait_limit=2)
    first = await capacity.acquire_request()
    second = await capacity.acquire_request()
    already_bound = await capacity.acquire_request()

    await first.enter_binding_wait()
    await second.enter_binding_wait()

    assert capacity.request_owners == 3
    assert capacity.binding_waiters == 2
    assert capacity.active_streams == 0
    with pytest.raises(ChatStreamCapacityExceeded):
        extra = await capacity.acquire_request()
        try:
            await extra.enter_binding_wait()
        finally:
            await extra.aclose()

    stream = await already_bound.promote_to_stream()
    assert capacity.request_owners == 3
    assert capacity.binding_waiters == 2
    assert capacity.active_streams == 1

    await asyncio.gather(first.aclose(), second.aclose(), stream.aclose())
    assert capacity.request_owners == 0
    assert capacity.binding_waiters == 0
    assert capacity.active_streams == 0


@pytest.mark.asyncio
async def test_promote_transfers_single_owner_and_all_closes_are_idempotent():
    """A non-atomic promotion can double-return or briefly add an owner."""
    capacity = StreamCapacity(limit=1, binding_wait_limit=1)
    request = await capacity.acquire_request()
    await request.enter_binding_wait()
    stream = await request.promote_to_stream()

    await asyncio.gather(
        request.aclose(), request.aclose(), stream.aclose(), stream.aclose()
    )

    assert capacity.request_owners == 0
    assert capacity.binding_waiters == 0
    assert capacity.active_streams == 0


@pytest.mark.asyncio
async def test_cancelled_binding_owner_releases_every_phase_counter():
    """Cancellation during run preparation must not strand request capacity."""
    capacity = StreamCapacity(limit=1, binding_wait_limit=1)
    entered = asyncio.Event()

    async def prepare_forever():
        request = await capacity.acquire_request()
        try:
            await request.enter_binding_wait()
            entered.set()
            await asyncio.Event().wait()
        finally:
            await request.aclose()

    task = asyncio.create_task(prepare_forever())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert capacity.request_owners == 0
    assert capacity.binding_waiters == 0
    assert capacity.active_streams == 0

    assert [event.phase for event in capacity.events] == [
        "preparation",
        "binding",
    ]
    assert capacity.events[-1].outcome == "released"
    assert capacity.events[-1].reason == "binding_owner_released"
    assert capacity.events[-1].request_owners == 0
    assert capacity.events[-1].binding_waiters == 0
    assert capacity.events[-1].active_streams == 0
    assert capacity.events[-1].duration_ms >= 0


@pytest.mark.asyncio
async def test_phase_metrics_record_atomic_promotion_and_stream_release():
    capacity = StreamCapacity(limit=1, binding_wait_limit=1)
    request = await capacity.acquire_request()
    await request.enter_binding_wait()
    stream = await request.promote_to_stream()
    await stream.aclose()

    assert [event.phase for event in capacity.events] == [
        "preparation",
        "binding",
        "stream",
    ]
    promoted = capacity.events[1]
    assert promoted.outcome == "promoted"
    assert promoted.binding_waiters == 0
    assert promoted.active_streams == 1
    released = capacity.events[-1]
    assert released.outcome == "released"
    assert released.reason == "stream_owner_released"
    assert released.request_owners == released.active_streams == 0


def test_binding_wait_configuration_defaults_to_32_and_fits_total_owners():
    settings = Settings(_env_file=None)
    assert settings.chat_stream_max_binding_waiters == 32
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            chat_stream_max_concurrent_streams=31,
            chat_stream_max_binding_waiters=32,
        )
