"""A cancelled owner must outlive its own cleanup.

The architecture review observed the opposite: cancelling a task inside
`db_work_session` returned the work permit and finished the owner while the
session's `close()` was still running. These tests pin the contract from the
outside. Every ordering here is fixed by an Event, so a run that happens to be
slow or fast cannot change the verdict: `close()` physically cannot finish
until the test releases it, and the owner must still be alive at that point.
"""

import asyncio

import pytest

from app.services.common import db_work_budget as budgets
from app.services.common.db_work_budget import DbWorkBudget

# Task 1 reproduces the defect on the path a request actually uses today.
# Task 2 removes the foreground semaphore and moves this constant to
# "background" so the identical lifetime assertions keep running.
ROLE = "foreground"


@pytest.fixture
def installed():
    budget = DbWorkBudget(foreground=2, background=1)
    budgets.install(budget)
    yield budget
    budgets.install(None)


class GatedSession:
    """A session whose close and invalidate finish only when the test says so."""

    def __init__(self, *, fail_close=False):
        self.close_started = asyncio.Event()
        self.allow_close = asyncio.Event()
        self.closed = asyncio.Event()
        self.invalidate_started = asyncio.Event()
        self.allow_invalidate = asyncio.Event()
        self.invalidated = asyncio.Event()
        self._fail_close = fail_close

    async def close(self):
        self.close_started.set()
        await self.allow_close.wait()
        if self._fail_close:
            raise RuntimeError("close failed")
        self.closed.set()

    async def invalidate(self):
        self.invalidate_started.set()
        await self.allow_invalidate.wait()
        self.invalidated.set()


class RecordingSession:
    """A session that records which cleanup leg ran and can fail either one."""

    def __init__(self, *, fail_close=False, fail_invalidate=False):
        self.calls = []
        self._fail_close = fail_close
        self._fail_invalidate = fail_invalidate

    async def close(self):
        self.calls.append("close")
        if self._fail_close:
            raise RuntimeError("close failed")

    async def invalidate(self):
        self.calls.append("invalidate")
        if self._fail_invalidate:
            raise RuntimeError("invalidate failed")


async def settle():
    """Let every currently runnable callback run before asserting."""
    for _ in range(20):
        await asyncio.sleep(0)


def start(session, role=ROLE):
    async def work():
        async with budgets.db_work_session(role, lambda: session):
            return

    return asyncio.create_task(work())


async def test_a_cancelled_owner_holds_its_permit_until_close_finishes(installed):
    session = GatedSession()
    task = start(session)
    await asyncio.wait_for(session.close_started.wait(), 1)
    assert installed.active[ROLE] == 1

    task.cancel()
    await settle()

    assert not session.closed.is_set()
    assert not task.done(), "the owner returned before its close finished"
    assert installed.active[ROLE] == 1, "the permit came back before close finished"

    session.allow_close.set()
    await asyncio.wait_for(session.closed.wait(), 1)
    with pytest.raises(asyncio.CancelledError):
        await task
    assert installed.active[ROLE] == 0


async def test_a_second_cancellation_during_close_does_not_shorten_the_permit(installed):
    session = GatedSession()
    task = start(session)
    await asyncio.wait_for(session.close_started.wait(), 1)

    task.cancel()
    await settle()
    task.cancel()
    await settle()

    assert not session.closed.is_set()
    assert not task.done(), "a repeated cancellation ended the owner early"
    assert installed.active[ROLE] == 1, "a repeated cancellation returned the permit early"

    session.allow_close.set()
    await asyncio.wait_for(session.closed.wait(), 1)
    with pytest.raises(asyncio.CancelledError):
        await task
    assert installed.active[ROLE] == 0


async def test_a_failed_close_holds_the_permit_until_invalidate_finishes(installed):
    session = GatedSession(fail_close=True)
    task = start(session)
    await asyncio.wait_for(session.close_started.wait(), 1)

    task.cancel()
    await settle()
    session.allow_close.set()
    await asyncio.wait_for(session.invalidate_started.wait(), 1)

    # A connection that could not be closed is being discarded. Cancelling again
    # here is the case that matters most: the pool must not get the slot back
    # while the driver still owns an uncertain connection.
    task.cancel()
    await settle()

    assert not session.invalidated.is_set()
    assert not task.done(), "the owner returned before its invalidate finished"
    assert installed.active[ROLE] == 1, "the permit came back before invalidate finished"

    session.allow_invalidate.set()
    await asyncio.wait_for(session.invalidated.wait(), 1)
    with pytest.raises(asyncio.CancelledError):
        await task
    assert installed.active[ROLE] == 0
    assert not session.closed.is_set()


async def test_each_cancelled_task_on_one_loop_keeps_its_own_permit(installed):
    """Two owners on the same loop each hold their own permit to their own close."""
    sessions = [GatedSession(), GatedSession()]
    tasks = [start(session) for session in sessions]
    for session in sessions:
        await asyncio.wait_for(session.close_started.wait(), 1)
    assert installed.active[ROLE] == 2

    tasks[0].cancel()
    await settle()
    assert installed.active[ROLE] == 2, "one cancellation returned more than its own permit"

    sessions[0].allow_close.set()
    await asyncio.wait_for(sessions[0].closed.wait(), 1)
    with pytest.raises(asyncio.CancelledError):
        await tasks[0]
    assert installed.active[ROLE] == 1

    sessions[1].allow_close.set()
    await asyncio.wait_for(tasks[1], 1)
    assert installed.active[ROLE] == 0


async def test_an_uncancelled_body_still_returns_its_permit_after_close(installed):
    session = GatedSession()
    task = start(session)
    await asyncio.wait_for(session.close_started.wait(), 1)
    assert installed.active[ROLE] == 1
    session.allow_close.set()
    await asyncio.wait_for(task, 1)
    assert session.closed.is_set()
    assert installed.active[ROLE] == 0


async def test_a_cancelled_body_discards_its_connection_without_closing(installed):
    """Closing a session whose cursor was just cancelled is the leg that hangs.

    The worker has always skipped straight to invalidate in this case. The
    request path now does the same, which also keeps the cancelled path, the one
    this stage exists for, inside a single cleanup deadline instead of two.
    """
    session = RecordingSession()
    started = asyncio.Event()

    async def work():
        async with budgets.db_work_session(ROLE, lambda: session):
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(work())
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert session.calls == ["invalidate"]
    assert installed.active[ROLE] == 0


async def test_a_cancelled_body_whose_cleanup_fails_still_ends_cancelled(installed):
    """A cancelled owner must not end as an ordinary error.

    Its caller is unwinding a cancellation. Handing back a RuntimeError instead
    would let a polling loop treat a broken cleanup as retryable work.
    """
    session = RecordingSession(fail_close=True, fail_invalidate=True)
    started = asyncio.Event()

    async def work():
        async with budgets.db_work_session(ROLE, lambda: session):
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(work())
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert installed.active[ROLE] == 0


async def test_a_recovered_close_failure_is_counted_and_not_raised(installed):
    """A request that already committed must not become a 500 over its cleanup.

    The connection is still discarded, and the failure is counted so a load run
    can tell a wedged close apart from ordinary latency.
    """
    session = RecordingSession(fail_close=True)
    before = installed.close_failed

    async with budgets.db_work_session(ROLE, lambda: session):
        pass

    assert session.calls == ["close", "invalidate"]
    assert installed.close_failed == before + 1
    assert installed.snapshot()["session_cleanup"]["close_failed"] == before + 1
    assert installed.active[ROLE] == 0


async def test_each_call_site_states_its_own_close_failure_policy():
    """The runner propagates a recovered close failure; the request path returns it."""
    from app.services.common import session_cleanup

    returning = RecordingSession(fail_close=True)
    failure = await session_cleanup.close_session(
        returning, interrupted=False, timeout=5, propagate_failure=False
    )
    assert isinstance(failure, RuntimeError)
    assert returning.calls == ["close", "invalidate"]

    raising = RecordingSession(fail_close=True)
    with pytest.raises(RuntimeError):
        await session_cleanup.close_session(
            raising, interrupted=False, timeout=5, propagate_failure=True
        )
    assert raising.calls == ["close", "invalidate"]

    interrupted = RecordingSession()
    assert await session_cleanup.close_session(
        interrupted, interrupted=True, timeout=5, propagate_failure=True
    ) is None
    assert interrupted.calls == ["invalidate"]


def test_a_new_event_loop_does_not_erase_a_live_owner():
    """A permit held past the end of one loop is still counted on the next one.

    The budget object outlives any single event loop and its semaphore cannot: a
    waiter parked on a finished loop can never be woken, so the next loop gets a
    fresh semaphore. What must not happen is the counters being zeroed while a
    previous owner still holds a physical connection. Two loops running at the
    same time are outside this contract, and the new loop's cap is not enforced
    against an owner that belongs to the old one.
    """
    budget = DbWorkBudget(foreground=2, background=1)
    # The manager is kept alive on purpose: dropping it would let the garbage
    # collector close the generator and release the permit, which is the
    # ordinary case and not the one under test.
    holders = []

    async def leak():
        manager = budget.slot(ROLE)
        await manager.__aenter__()  # deliberately never exited
        holders.append(manager)

    async def probe():
        async with budget.slot(ROLE):
            return budget.active[ROLE]

    # asyncio.run() shuts down async generators on its way out, which would end
    # the owner for us. Driving the loops directly is what keeps it alive.
    first, second = asyncio.new_event_loop(), asyncio.new_event_loop()
    try:
        first.run_until_complete(leak())
        assert budget.active[ROLE] == 1
        assert second.run_until_complete(probe()) == 2, "the live owner was erased"
        assert budget.active[ROLE] == 1
        assert budget.waiting[ROLE] == 0
    finally:
        holders.clear()
        first.run_until_complete(first.shutdown_asyncgens())
        second.run_until_complete(second.shutdown_asyncgens())
        first.close()
        second.close()
