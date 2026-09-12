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
async def test_binding_wait_never_spends_stream_capacity_or_rejects():
    """A binding-wait bound would reject the third lease here."""
    capacity = StreamCapacity(limit=4)
    leases = [await capacity.acquire_request() for _ in range(4)]
    for lease in leases:
        await lease.enter_binding_wait()

    assert capacity.binding_waiters == 4
    assert capacity.active_streams == 0
    assert capacity.request_owners == 4

    with pytest.raises(ChatStreamCapacityExceeded):
        await capacity.acquire_request()
    assert capacity.events[-1].reason == "request_owner_capacity_full"

    await asyncio.gather(*(lease.aclose() for lease in leases))
    assert capacity.binding_waiters == capacity.request_owners == 0

    # 상한 매개변수와 스냅샷 limits 항목이 함께 사라진다.
    with pytest.raises(TypeError):
        StreamCapacity(limit=4, binding_wait_limit=4)
    assert "binding_waiters" not in capacity.snapshot()["limits"]


@pytest.mark.asyncio
async def test_a_binding_owner_keeps_its_ownership_and_publishes_why_it_waited():
    """A finer binding reason must not move the owner out of the request limit.

    The wait is attributed by measured time, so an owner that waited on an
    earlier call's barrier and then on its own session bind reports both and is
    named after the longer one. It stays one owner throughout.
    """
    from app.services.common import command_stages

    command_stages.reset()
    command_stages.bind(request_id="request-1", call_id=7)
    capacity = StreamCapacity(limit=2)
    lease = await capacity.acquire_request()
    await lease.enter_binding_wait()
    command_stages.add_binding_wait("previous_call_barrier", 2_000_000)
    command_stages.add_binding_wait("session_due", 8_000_000)
    assert capacity.request_owners == 1 and capacity.binding_waiters == 1
    stream = await lease.promote_to_stream()
    assert capacity.request_owners == 1 and capacity.binding_waiters == 0
    await stream.aclose()
    assert capacity.request_owners == 0

    binding = next(
        row for row in command_stages.drain()
        if row["event"] == "command_stage_nested" and row.get("segment") == "binding"
    )
    assert binding["call_id"] == 7 and binding["request_id"] == "request-1"
    assert binding["reason"] == "session_due"
    assert binding["reason_ms"] == {"previous_call_barrier": 2.0, "session_due": 8.0}
    command_stages.reset()


@pytest.mark.asyncio
async def test_promote_transfers_single_owner_and_all_closes_are_idempotent():
    """A non-atomic promotion can double-return or briefly add an owner."""
    capacity = StreamCapacity(limit=1)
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
    capacity = StreamCapacity(limit=1)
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
    capacity = StreamCapacity(limit=1)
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


def test_binding_wait_setting_is_gone_and_phase_limits_still_validate():
    settings = Settings(_env_file=None)
    assert not hasattr(settings, "chat_stream_max_binding_waiters")
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            chat_stream_max_concurrent_streams=31,
            chat_stream_max_preparing_requests=32,
        )
