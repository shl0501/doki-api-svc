import asyncio
from types import SimpleNamespace

import pytest

from app.services.character import chat_svc
from app.services.chat_stream import retrieval
from tests.chat_clients import make_chat


def test_unlimited_wait_mode_accepts_none():
    from app.services.common.capacity import BoundedBudget

    budget = BoundedBudget(4, max_waiters=None, wait_seconds=None)
    assert budget.max_waiters is None
    assert budget.wait_seconds is None
    assert budget.snapshot()["max_waiters"] is None


@pytest.mark.parametrize("kwargs", [
    {"max_waiters": -1, "wait_seconds": 0.25},
    {"max_waiters": True, "wait_seconds": 0.25},
    {"max_waiters": 1, "wait_seconds": 0.0},
    {"max_waiters": 1, "wait_seconds": float("inf")},
    {"max_waiters": 1, "wait_seconds": float("nan")},
])
def test_still_rejects_invalid_wait_configuration(kwargs):
    from app.services.common.capacity import BoundedBudget

    with pytest.raises(ValueError):
        BoundedBudget(4, **kwargs)


async def test_independent_history_sweeps_share_limit_and_leave_finalization_reserve(monkeypatch):
    from app.services.common.capacity import CapacityBudgets, capacity_scope, install_budgets

    budgets = CapacityBudgets(short=1, history=2, finalization=1, max_waiters=8, wait_seconds=1)
    install_budgets(budgets)
    entered = asyncio.Queue()
    release = asyncio.Event()
    active = 0
    maximum = 0

    async def source(chat, member, run, client):
        nonlocal active, maximum
        active += 1
        maximum = max(maximum, active)
        await entered.put(run)
        try:
            await release.wait()
            return 200, {"runId": run}
        finally:
            active -= 1

    monkeypatch.setattr(chat_svc, "generation_result", source)
    def turn(i):
        return SimpleNamespace(id=str(i), member_id=1, chat_svc_run_id=str(i), client_message_id=str(i))
    tasks = [asyncio.create_task(retrieval._read_many(make_chat(), [turn(i)], cache={})) for i in range(6)]
    try:
        await asyncio.wait_for(entered.get(), 1)
        await asyncio.wait_for(entered.get(), 1)
        await asyncio.sleep(0.02)
        assert entered.empty(), "independent requests exceeded shared history capacity"
        with capacity_scope("finalization"):
            final = asyncio.create_task(retrieval._read_many(make_chat(), [turn("final")], cache={}))
        tasks.append(final)
        assert await asyncio.wait_for(entered.get(), 1) == "final"
        assert maximum == 3
    finally:
        release.set()
        await asyncio.gather(*tasks)
        install_budgets(None)


async def test_budget_queue_overflow_timeout_and_cancellation_return_every_permit():
    from app.services.common.capacity import BoundedBudget, CapacityExceeded

    budget = BoundedBudget(1, max_waiters=1, wait_seconds=0.05)
    entered = asyncio.Event()
    async def wait():
        async with budget.permit():
            entered.set()
    async with budget.permit():
        queued = asyncio.create_task(wait())
        await asyncio.sleep(0)
        with pytest.raises(CapacityExceeded):
            async with budget.permit():
                pytest.fail("overflow admitted")
        queued.cancel()
        with pytest.raises(asyncio.CancelledError):
            await queued
        with pytest.raises(CapacityExceeded):
            await wait()
    assert budget.active == budget.waiting == 0
    await wait()
    assert entered.is_set()
    assert budget.active == budget.waiting == 0


async def test_transport_and_voice_replay_share_short_lane_and_leave_history_and_finalization(monkeypatch):
    import httpx
    from app.config import Settings
    from app.services.character.chat_svc_http import ChatSvcRest
    from app.services.common.capacity import CapacityBudgets, capacity_scope, install_budgets
    from app.services.conversation_voice.voice_assets import VoiceDeliveryClient, VoiceUnavailable

    budgets = CapacityBudgets(short=1, history=1, finalization=1, max_waiters=0, wait_seconds=0.03)
    install_budgets(budgets)
    entered = asyncio.Queue()
    release = asyncio.Event()
    async def handler(request):
        await entered.put(request.url.path)
        await release.wait()
        return httpx.Response(200, json={})
    opts = Settings(_env_file=None, chat_svc_base_url="https://chat.test",
        voice_service_url="https://voice.test", voice_service_token="fake")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rest = ChatSvcRest(client, opts)
        replay = VoiceDeliveryClient(client, opts)
        first = asyncio.create_task(rest.get("/short", member_id=1))
        await asyncio.wait_for(entered.get(), 1)
        # 다시 듣기 조회도 같은 short 레인이다 — 레인이 차 있으면 voice-svc 를 두드리지 않고 올린다.
        with pytest.raises(VoiceUnavailable):
            await replay.lookup(run_id="run", turn_ref="0")
        history = asyncio.create_task(rest.get(rest.generation_path("run", "client"), member_id=1))
        assert await asyncio.wait_for(entered.get(), 1) == "/v1/runs/run/generation"
        with capacity_scope("finalization"):
            final = asyncio.create_task(rest.get("/final", member_id=1))
        assert await asyncio.wait_for(entered.get(), 1) == "/final"
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        release.set()
        await asyncio.gather(history, final)
        assert (await rest.get("/after", member_id=1)).status_code == 200
    assert all(lane.active == lane.waiting == 0 for lane in budgets.lanes.values())
    install_budgets(None)


@pytest.mark.parametrize("overrides", [
    {"chat_rest_http_max_connections": 19},
    {"db_background_max_connections": 0, "api_process_role": "combined"},
    {"chat_rest_max_waiters": -1},
    {"chat_rest_wait_seconds": float("inf")},
    {"chat_svc_timeout_seconds": 0},
    {"call_finalization_poll_seconds": float("inf")},
    {"api_provider_wait_seconds": float("inf")},
])
def test_invalid_pool_allocations_fail_configuration(overrides):
    from app.config import Settings
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **overrides)


async def test_child_task_cannot_borrow_parent_transport_permit():
    from app.services.common.capacity import CapacityBudgets, CapacityExceeded
    budgets = CapacityBudgets(short=1, history=1, finalization=1, max_waiters=0, wait_seconds=0.01)
    async def child():
        async with budgets.permit():
            return "borrowed"
    async with budgets.permit():
        # Inline transport in the same lookup task may reuse its owned permit.
        async with budgets.permit():
            assert budgets.lanes["short"].active == 1
        with pytest.raises(CapacityExceeded):
            await asyncio.create_task(child())
        other = CapacityBudgets(short=1, history=1, finalization=1, max_waiters=0, wait_seconds=0.01)
        async with other.permit():
            assert other.lanes["short"].active == 1
    assert budgets.lanes["short"].active == 0


async def test_capacity_metrics_record_purpose_wait_outcome_and_cancel_cleanup():
    from app.services.common.capacity import BoundedBudget

    budget = BoundedBudget(1, max_waiters=1, wait_seconds=1, name="finalization")
    entered = asyncio.Event()

    async def queued():
        async with budget.permit(purpose="end"):
            entered.set()

    async with budget.permit(purpose="check"):
        task = asyncio.create_task(queued())
        while budget.waiting != 1:
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    assert budget.active == budget.waiting == 0
    cancelled = next(event for event in budget.events if event.outcome == "cancelled")
    assert cancelled.purpose == "end"
    assert cancelled.reason == "capacity_wait_cancelled"
    assert cancelled.wait_ms >= 0
    assert cancelled.active == 1
    assert cancelled.waiting == 0
    completed = budget.events[-1]
    assert completed.purpose == "check"
    assert completed.outcome == "completed"
    assert completed.active == completed.waiting == 0


async def test_capacity_wait_metric_excludes_time_spent_executing(monkeypatch):
    from types import SimpleNamespace
    from app.services.common import capacity

    clock = [0.0]
    monkeypatch.setattr(capacity, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    budget = capacity.BoundedBudget(1, max_waiters=1, wait_seconds=1)
    async with budget.permit(purpose="end"):
        clock[0] = 120.0
    assert budget.events[-1].wait_ms == 0.0
    assert budget.active == budget.waiting == 0
