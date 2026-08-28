import asyncio

import pytest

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
