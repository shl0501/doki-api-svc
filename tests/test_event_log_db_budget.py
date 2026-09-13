"""The event-log worker is background DB work and draws a permit like one.

R01 left one caller outside the ceiling: the logging worker inherits the default
foreground role and opened its session without overriding it, so four budgeted
background sessions plus this one could occupy five connections while the
background gauge reported four. Ordering here is fixed with asyncio.Event, so
nothing waits on a duration, and no database is used.
"""

import asyncio

import pytest

from app.services.common import db_work_budget as budgets
from app.services.common.db_work_budget import DbWorkBudget
from app.services.observability import events


@pytest.fixture
def installed():
    budget = DbWorkBudget(background=1)
    budgets.install(budget)
    yield budget
    budgets.install(None)


@pytest.fixture(autouse=True)
async def stopped_worker():
    yield
    await events.stop()
    events._queue = None


class _Session:
    """Just enough session to observe who is holding what during the write."""

    def __init__(self, observed, *, block=None):
        self._observed = observed
        self._block = block
        self.rows = []

    def add_all(self, rows):
        self.rows.extend(rows)

    async def commit(self):
        self._observed.append(
            {"active": budgets.budget().active, "role": budgets.current_role()}
        )
        if self._block is not None:
            self._block["writing"].set()
            await self._block["release"].wait()

    async def close(self):
        return None

    async def invalidate(self):
        return None


def _install_factory(monkeypatch, factory):
    import app.db.session as session_module

    monkeypatch.setattr(session_module, "AsyncSessionLocal", factory, raising=False)


async def _hold(budget):
    async with budget.slot("background"):
        return budget.active


async def test_the_event_log_worker_holds_a_background_permit_while_it_writes(
    installed, monkeypatch
):
    observed = []
    block = {"writing": asyncio.Event(), "release": asyncio.Event()}
    _install_factory(monkeypatch, lambda: _Session(observed, block=block))

    events.start()
    # A full batch flushes on arrival, so the worker never waits on FLUSH_INTERVAL.
    for index in range(events.BATCH):
        events.record("test.event", detail={"index": index})

    async with asyncio.timeout(5):
        await block["writing"].wait()
    assert observed == [{"active": 1, "role": "background"}]

    # The ceiling is one, so while that write holds the permit a second background
    # session must park instead of opening a further connection behind the gauge.
    waiter = asyncio.create_task(_hold(installed))
    async with asyncio.timeout(5):
        while installed.waiting == 0:
            await asyncio.sleep(0)
    assert installed.active == 1 and installed.waiting == 1

    block["release"].set()
    async with asyncio.timeout(5):
        assert await waiter == 1


async def test_the_shutdown_flush_is_background_work_too(installed, monkeypatch):
    observed = []
    _install_factory(monkeypatch, lambda: _Session(observed))

    events.start()
    # Fewer than one batch, so nothing is written until stop() drains the tail.
    events.record("test.event", detail={"index": 0})
    async with asyncio.timeout(5):
        while events._queue.qsize():
            await asyncio.sleep(0)
    assert observed == []

    await events.stop()
    assert observed == [{"active": 1, "role": "background"}]
