"""Neither role may starve the other, and no permit survives a cancelled body."""

import asyncio

import pytest
import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import Settings
from app.services.common import db_work_budget as budgets
from app.services.common.db_work_budget import DbWorkBudget, shares


@pytest.fixture
def installed():
    budget = DbWorkBudget(foreground=2, background=1)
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


def test_the_split_keeps_the_single_pool_total():
    settings = Settings(_env_file=None, db_pool_size=5, db_max_overflow=10,
                        db_background_max_connections=4)
    assert shares(settings) == {"foreground": 11, "background": 4}
    assert sum(shares(settings).values()) == 15


def test_a_single_role_process_owns_the_whole_pool():
    for role, expected in (("http", "foreground"), ("control", "background")):
        settings = Settings(_env_file=None, api_process_role=role,
                            db_pool_size=5, db_max_overflow=10)
        split = shares(settings)
        assert split[expected] == 15 and split[expected == "foreground" and "background" or "foreground"] == 0


def test_a_mixed_process_must_leave_both_roles_a_share():
    for background in (0, 15, 20):
        settings = Settings.model_construct(
            api_process_role="combined", db_pool_size=5, db_max_overflow=10,
            db_background_max_connections=background,
        )
        with pytest.raises(ValueError):
            shares(settings)


async def test_a_saturated_background_share_still_lets_requests_through(installed):
    held = asyncio.Event()
    release = asyncio.Event()

    async def background():
        async with installed.slot("background"):
            held.set()
            await release.wait()

    task = asyncio.create_task(background())
    await held.wait()
    assert installed.active["background"] == installed.limits["background"]

    async with installed.slot("foreground"):
        assert installed.active["foreground"] == 1
    release.set()
    await task


async def test_a_saturated_foreground_share_still_lets_one_worker_through(installed):
    entered = asyncio.Barrier(installed.limits["foreground"] + 1)
    release = asyncio.Event()

    async def foreground():
        async with installed.slot("foreground"):
            await entered.wait()
            await release.wait()

    tasks = [asyncio.create_task(foreground()) for _ in range(installed.limits["foreground"])]
    await entered.wait()

    async with asyncio.timeout(5):
        async with installed.slot("background"):
            assert installed.active["background"] == 1
    release.set()
    await asyncio.gather(*tasks)


async def test_a_full_share_makes_the_next_caller_wait_not_fail(installed):
    release = asyncio.Event()
    running = asyncio.Event()

    async def hold():
        async with installed.slot("background"):
            running.set()
            await release.wait()

    task = asyncio.create_task(hold())
    await running.wait()
    waiter = asyncio.create_task(_take(installed, "background"))
    await asyncio.sleep(0)
    assert installed.waiting["background"] == 1
    assert not waiter.done()
    release.set()
    await task
    assert await asyncio.wait_for(waiter, 5) == "acquired"


async def _take(budget, role):
    async with budget.slot(role):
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
    waiter = asyncio.create_task(_take(installed, "background"))
    await asyncio.sleep(0)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    release.set()
    await task
    assert installed.active == {"foreground": 0, "background": 0}
    assert installed.waiting == {"foreground": 0, "background": 0}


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

    assert installed.active["background"] == 0
    assert held["count"] == 0
    await engine.dispose()


async def test_a_commit_failure_returns_its_permit_and_its_connection(installed):
    engine, held = counted_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)

    with pytest.raises(RuntimeError):
        async with budgets.db_work_session("foreground", factory) as db:
            await db.execute(sa.text("select 1"))
            raise RuntimeError("commit failed")

    assert installed.active["foreground"] == 0
    assert held["count"] == 0
    await engine.dispose()


async def test_child_tasks_take_their_own_permits_instead_of_inheriting(installed):
    engine, _ = counted_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    entered = asyncio.Barrier(3)
    release = asyncio.Event()

    async def child():
        async with budgets.db_work_session("foreground", factory):
            await entered.wait()
            await release.wait()

    tasks = [asyncio.create_task(child()) for _ in range(2)]
    await entered.wait()
    assert installed.active["foreground"] == 2
    assert installed.max_observed["foreground"] == 2
    release.set()
    await asyncio.gather(*tasks)
    assert installed.active["foreground"] == 0
    await engine.dispose()


async def test_the_role_follows_the_running_context(installed):
    assert budgets.current_role() == "foreground"
    with budgets.use_role("background"):
        assert budgets.current_role() == "background"
        async with budgets.db_work_slot():
            assert installed.active["background"] == 1
    assert budgets.current_role() == "foreground"
    async with budgets.db_work_slot():
        assert installed.active["foreground"] == 1


async def test_a_single_role_process_does_not_reject_stray_work():
    budget = DbWorkBudget(foreground=3, background=0)
    budgets.install(budget)
    try:
        async with budget.slot("background"):
            # The whole pool belongs to the only role this process runs.
            assert budget.active["foreground"] == 1
    finally:
        budgets.install(None)


async def test_a_request_waiting_on_settlement_holds_no_role_permit(installed):
    """The request-scoped dependency session must never hold a share while idle.

    A waiting /end holds its session for the whole request but releases its
    connection between transactions. Budgeting that lifetime let a few waiters
    own the entire foreground share and blocked every other request.
    """
    from app.db.session import get_db

    generator = get_db()
    session = await anext(generator)
    try:
        assert installed.active["foreground"] == 0
        async with installed.slot("foreground"):
            assert installed.active["foreground"] == 1
    finally:
        await session.close()
        await generator.aclose()
    assert installed.active["foreground"] == 0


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
