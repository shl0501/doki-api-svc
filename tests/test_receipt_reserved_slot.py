import asyncio
from contextlib import AsyncExitStack

import pytest

from app.services.common.capacity import BoundedBudget, CapacityExceeded


def reserved():
    from app.services.common.capacity import ReceiptReservedBudget
    return ReceiptReservedBudget(4, max_waiters=4, wait_seconds=.2)


async def test_receipt_enters_reserved_slot_even_when_normal_waiters_full():
    budget = reserved()
    tasks = []
    async with AsyncExitStack() as stack:
        for _ in range(3):
            await stack.enter_async_context(budget.permit())
        async def wait_normal():
            async with budget.permit():
                pass
        tasks = [asyncio.create_task(wait_normal()) for _ in range(4)]
        try:
            await asyncio.sleep(0)
            assert budget.waiting == 4
            async with budget.receipt_permit():
                assert budget.active == 4 and budget.waiting == 4
                with pytest.raises(CapacityExceeded):
                    async with budget.receipt_permit():
                        pytest.fail('global waiting limit exceeded')
                with pytest.raises(CapacityExceeded):
                    async with budget.permit():
                        pytest.fail('global waiting limit exceeded')
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    assert budget.active == budget.waiting == 0
    snap = budget.snapshot()
    assert snap['limit'] == 4 and snap['max_waiters'] == 4
    assert snap['partitions'] == {'normal': {'limit': 3, 'active': 0, 'waiting': 0},
                                   'receipt': {'limit': 1, 'active': 0, 'waiting': 0}}


async def test_reserved_slot_is_not_borrowed_by_normal_work():
    budget = reserved()
    async with AsyncExitStack() as stack:
        for _ in range(3):
            await stack.enter_async_context(budget.permit())
        with pytest.raises(CapacityExceeded):
            async with budget.permit():
                pytest.fail('idle reserved slot borrowed')
        assert budget.active == 3 and budget.waiting == 0


@pytest.mark.parametrize('kind', ['normal', 'receipt'])
async def test_partition_owner_error_and_cancellation_release_all_counts(kind):
    budget = reserved()
    enter = budget.permit if kind == 'normal' else budget.receipt_permit
    for error in (ValueError('test'), asyncio.CancelledError()):
        with pytest.raises(type(error)):
            async with enter():
                raise error
        assert budget.active == budget.waiting == 0
        assert budget.snapshot()['partitions'][kind]['active'] == 0


async def test_default_budget_receipts_share_all_slots():
    budget = BoundedBudget(4, max_waiters=4, wait_seconds=.1)
    async with AsyncExitStack() as stack:
        for _ in range(4):
            await stack.enter_async_context(budget.receipt_permit())
        assert budget.active == 4
        assert 'partitions' not in budget.snapshot()


def test_flag_defaults_off_and_rejects_single_slot():
    from app.config import Settings
    assert not Settings(_env_file=None).chat_receipt_reserved_slot_enabled
    with pytest.raises(ValueError, match='requires.*2'):
        Settings(_env_file=None, chat_receipt_reserved_slot_enabled=True, call_finalization_concurrency=1)


async def test_both_partitions_share_four_waiters_and_cancel_cleanly():
    budget = reserved()
    tasks = []
    async with AsyncExitStack() as stack:
        for _ in range(3):
            await stack.enter_async_context(budget.permit())
        await stack.enter_async_context(budget.receipt_permit())
        async def wait(enter):
            async with enter():
                pass
        tasks = [asyncio.create_task(wait(enter)) for enter in
                 (budget.permit, budget.receipt_permit, budget.permit, budget.receipt_permit)]
        try:
            await asyncio.sleep(0)
            assert budget.active == 4 and budget.waiting == 4
            parts = budget.snapshot()['partitions']
            assert parts['normal']['waiting'] == parts['receipt']['waiting'] == 2
            with pytest.raises(CapacityExceeded):
                async with budget.permit():
                    pass
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
    assert budget.active == budget.waiting == 0
    assert all(event.active <= 4 and event.waiting <= 4 for event in budget.events)


@pytest.mark.parametrize('enabled', [False, True])
async def test_worker_budget_factory_selects_partition_only_when_enabled(monkeypatch, enabled):
    from app.config import get_settings
    from app.services.conversation import finalization_worker as worker
    from app.services.common.capacity import ReceiptReservedBudget
    settings = get_settings().model_copy(update={
        'call_finalization_concurrency': 4, 'chat_receipt_reserved_slot_enabled': enabled})
    monkeypatch.setattr(worker, 'get_settings', lambda: settings)
    monkeypatch.setattr(worker, 'execution_lane', None)
    monkeypatch.setattr(worker, 'execution_lane_loop', None)
    budget = worker.execution_budget()
    assert isinstance(budget, ReceiptReservedBudget) == enabled
    assert budget.limit == budget.max_waiters == 4
    assert worker.execution_budget() is budget
