"""Background work has a ceiling, requests do not, and no permit outlives a body."""

import asyncio

import pytest
import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import Settings
from app.services.common import db_work_budget as budgets
from app.services.common.db_work_budget import DbWorkBudget, background_limit
from tests.chat_clients import make_chat


@pytest.fixture
def installed():
    budget = DbWorkBudget(background=1)
    budgets.install(budget)
    yield budget
    budgets.install(None)


def counted_engine():
    """Count checkouts by event, since an in-memory pool exposes no gauge."""
    engine = create_async_engine("sqlite+aiosqlite://")
    held = {"count": 0}
    event.listen(engine.sync_engine, "checkout", lambda *_: held.__setitem__("count", held["count"] + 1))
    event.listen(engine.sync_engine, "checkin", lambda *_: held.__setitem__("count", held["count"] - 1))
    return engine, held


def test_the_ceiling_is_the_configured_background_share():
    settings = Settings(_env_file=None, db_pool_size=5, db_max_overflow=10,
                        db_background_max_connections=4)
    assert background_limit(settings) == 4


def test_a_single_role_process_is_capped_only_by_its_own_pool():
    for role in ("http", "control"):
        settings = Settings(_env_file=None, api_process_role=role,
                            db_pool_size=5, db_max_overflow=10)
        assert background_limit(settings) == 15


def test_a_mixed_process_must_leave_both_roles_a_share():
    for background in (0, 15, 20):
        settings = Settings.model_construct(
            api_process_role="combined", db_pool_size=5, db_max_overflow=10,
            db_background_max_connections=background,
        )
        with pytest.raises(ValueError):
            background_limit(settings)


def test_the_ceiling_must_be_a_positive_integer():
    for background in (0, -1, 1.0, True):
        with pytest.raises(ValueError):
            DbWorkBudget(background=background)


async def test_a_saturated_background_ceiling_still_lets_requests_through(installed):
    held = asyncio.Event()
    release = asyncio.Event()

    async def background():
        async with installed.slot("background"):
            held.set()
            await release.wait()

    task = asyncio.create_task(background())
    await held.wait()
    assert installed.active == installed.limit

    # No permit exists on this path, so a full background ceiling cannot hold a
    # request up even for a moment.
    async with asyncio.timeout(5):
        async with installed.slot("foreground"):
            assert installed.active == installed.limit
    release.set()
    await task


async def test_request_work_never_queues_behind_itself(installed):
    """Requests are bounded by the pool and by request ownership, not here."""
    entered = asyncio.Barrier(21)
    release = asyncio.Event()

    async def request():
        async with installed.slot("foreground"):
            await entered.wait()
            await release.wait()

    tasks = [asyncio.create_task(request()) for _ in range(20)]
    async with asyncio.timeout(5):
        await entered.wait()
    assert installed.active == 0 and installed.waiting == 0
    release.set()
    await asyncio.gather(*tasks)


async def test_a_full_ceiling_makes_the_next_worker_wait_not_fail(installed):
    release = asyncio.Event()
    running = asyncio.Event()

    async def hold():
        async with installed.slot("background"):
            running.set()
            await release.wait()

    task = asyncio.create_task(hold())
    await running.wait()
    waiter = asyncio.create_task(_take(installed))
    await asyncio.sleep(0)
    assert installed.waiting == 1
    assert not waiter.done()
    release.set()
    await task
    assert await asyncio.wait_for(waiter, 5) == "acquired"


async def _take(budget):
    async with budget.slot("background"):
        return "acquired"


async def test_cancelling_a_waiter_leaves_no_permit_behind(installed):
    release = asyncio.Event()
    running = asyncio.Event()

    async def hold():
        async with installed.slot("background"):
            running.set()
            await release.wait()

    task = asyncio.create_task(hold())
    await running.wait()
    waiter = asyncio.create_task(_take(installed))
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    release.set()
    await task
    assert installed.active == 0
    assert installed.waiting == 0


async def test_a_cancelled_body_returns_its_permit_and_its_connection(installed):
    engine, held = counted_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    started = asyncio.Event()

    async def work():
        async with budgets.db_work_session("background", factory) as db:
            await db.execute(sa.text("select 1"))
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(work())
    await started.wait()
    assert held["count"] == 1
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert installed.active == 0
    assert held["count"] == 0
    await engine.dispose()


async def test_a_commit_failure_returns_its_connection(installed):
    engine, held = counted_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)

    with pytest.raises(RuntimeError):
        async with budgets.db_work_session("foreground", factory) as db:
            await db.execute(sa.text("select 1"))
            raise RuntimeError("commit failed")

    assert installed.active == 0
    assert held["count"] == 0
    await engine.dispose()


async def test_child_tasks_take_their_own_permits_instead_of_inheriting(installed):
    engine, _ = counted_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    budgets.install(DbWorkBudget(background=2))
    budget = budgets.budget()
    entered = asyncio.Barrier(3)
    release = asyncio.Event()

    async def child():
        async with budgets.db_work_session("background", factory):
            await entered.wait()
            await release.wait()

    tasks = [asyncio.create_task(child()) for _ in range(2)]
    await entered.wait()
    assert budget.active == 2
    assert budget.max_observed == 2
    release.set()
    await asyncio.gather(*tasks)
    assert budget.active == 0
    await engine.dispose()


async def test_the_role_follows_the_running_context(installed):
    assert budgets.current_role() == "foreground"
    with budgets.use_role("background"):
        assert budgets.current_role() == "background"
        async with budgets.db_work_slot():
            assert installed.active == 1
    assert budgets.current_role() == "foreground"
    async with budgets.db_work_slot():
        # Request work is classified, not budgeted.
        assert installed.active == 0


def test_the_snapshot_names_what_it_actually_governs(installed):
    snapshot = installed.snapshot()
    assert set(snapshot) == {"background_db_work", "session_cleanup"}
    assert snapshot["background_db_work"] == {
        "limit": 1, "active": 0, "waiting": 0, "max_observed": 0,
    }
    # Cleanup failures are a process counter, not part of either share.
    assert snapshot["session_cleanup"] == {"close_failed": 0}


async def test_a_request_waiting_on_settlement_holds_no_permit(installed):
    """The request-scoped dependency session must never hold a share while idle.

    A waiting /end holds its session for the whole request but releases its
    connection between transactions. Budgeting that lifetime let a few waiters
    own the entire foreground share and blocked every other request. There is no
    foreground share left to own, and this pins that the observation itself still
    costs no background permit either.
    """
    from app.db.session import get_db

    generator = get_db()
    session = await anext(generator)
    try:
        assert installed.active == 0
        async with installed.slot("background"):
            assert installed.active == 1
    finally:
        await session.close()
        await generator.aclose()
    assert installed.active == 0


async def test_a_hundred_requests_waiting_on_settlement_hold_no_permit_or_connection(
    installed, monkeypatch
):
    """A hundred /end requests park on their settlement at the same time.

    Each one runs the real request-scoped dependency: it opens `get_db`, commits
    its acceptance transaction, waits inside the runner's observation, and then
    uses the same session again, which is the accept-commit, wait, refresh shape
    `/end` itself has. An Event holds them there rather than load.

    This is what made `get_db` unbudgeted in the first place. A waiting request
    keeps its session for the whole request but must own no share and no
    connection while it is idle, and must not hold up anyone else's short
    transaction. `AsyncSessionLocal` is pointed at the test engine because the
    application engine addresses a PostgreSQL that unit tests do not run; the
    dependency itself is the real one.
    """
    from app.db import session as db_session
    from app.services.conversation import finalization_worker as worker

    engine, held = counted_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(db_session, "AsyncSessionLocal", factory)
    runner = worker.FinalizationWorker(factory, make_chat(), observers_enabled=True)

    generators, sessions = [], []
    for _ in range(100):
        generator = db_session.get_db()
        request_session = await anext(generator)
        await request_session.execute(sa.text("select 1"))
        await request_session.commit()  # the /end acceptance commit
        generators.append(generator)
        sessions.append(request_session)

    observing = asyncio.Barrier(101)
    settled = asyncio.Event()

    async def end_request(index):
        async with runner.observe(f"run-{index}", purpose="end"):
            await observing.wait()
            await settled.wait()

    tasks = [asyncio.create_task(end_request(index)) for index in range(100)]
    try:
        async with asyncio.timeout(10):
            await observing.wait()
        assert runner._observer_count == 100
        assert installed.active == 0 and installed.waiting == 0
        assert held["count"] == 0, "a waiting request kept its connection"

        async with asyncio.timeout(5):
            async with budgets.db_work_session("foreground", factory) as db:
                assert await db.scalar(sa.text("select 1")) == 1
        async with asyncio.timeout(5):
            async with budgets.db_work_session("background", factory) as db:
                assert await db.scalar(sa.text("select 1")) == 1
                assert installed.active == 1

        # The settlement arrived; the request reads through its own session again.
        assert await sessions[0].scalar(sa.text("select 1")) == 1
    finally:
        settled.set()
        await asyncio.gather(*tasks, return_exceptions=True)
        for request_session, generator in zip(sessions, generators):
            await request_session.close()
            await generator.aclose()
        await engine.dispose()

    assert runner._observer_count == 0
    assert installed.active == 0
    assert held["count"] == 0


def test_every_application_checkout_goes_through_a_role():
    """No unclassified path may open a session behind the budget's back."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parent.parent / "app"
    allowed = {"db/session.py", "services/common/db_work_budget.py"}
    offenders = [
        str(path.relative_to(root))
        for path in root.rglob("*.py")
        if "AsyncSessionLocal()" in path.read_text()
        and str(path.relative_to(root)) not in allowed
    ]
    assert offenders == []
