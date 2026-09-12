"""Native deadline checks require an explicitly supplied disposable PostgreSQL."""

import asyncio
import os
import uuid

import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.config import Settings
from app.db.session import create_application_engine
from app.services.common import db_work_budget as budgets
from app.services.common.db_work_budget import DbWorkBudget


@pytest_asyncio.fixture
async def deadline_engine():
    url = os.getenv("FINALIZATION_TEST_DATABASE_URL")
    if not url:
        pytest.skip("FINALIZATION_TEST_DATABASE_URL is required for disposable PostgreSQL deadline tests")
    settings = Settings(_env_file=None, db_lock_timeout_seconds=0.05,
                        db_statement_timeout_seconds=0.1, db_command_timeout_seconds=0.2,
                        db_connect_timeout_seconds=0.2, db_pool_timeout_seconds=0.05,
                        call_finalization_db_timeout_seconds=1)
    engine = create_application_engine(settings, url=url)
    try:
        yield engine
    finally:
        assert engine.pool.checkedout() == 0
        await engine.dispose()


async def test_postgres_server_applies_statement_deadline(deadline_engine):
    async with deadline_engine.connect() as conn:
        assert await conn.scalar(text("SHOW statement_timeout")) == "100ms"
        assert await conn.scalar(text("SHOW lock_timeout")) == "50ms"
        with pytest.raises(DBAPIError) as failure:
            await asyncio.wait_for(conn.execute(text("SELECT pg_sleep(5)")), 1)
        assert failure.value.orig.sqlstate == "57014"


async def test_postgres_lock_deadline_rolls_back_and_releases_checkout(deadline_engine):
    key = uuid.uuid4().int % (2**63)
    async with deadline_engine.begin() as holder:
        await holder.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
        async with deadline_engine.connect() as waiter:
            with pytest.raises(DBAPIError) as failure:
                await asyncio.wait_for(waiter.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key}), 1)
            assert failure.value.orig.sqlstate == "55P03"
    assert deadline_engine.pool.checkedout() == 0


async def test_postgres_pool_deadline_keeps_existing_capacity(deadline_engine):
    held = []
    try:
        assert deadline_engine.pool.size() == 5
        for _ in range(15):
            held.append(await deadline_engine.connect())
        with pytest.raises(PoolTimeoutError):
            await asyncio.wait_for(deadline_engine.connect(), 1)
        await held.pop().close()
        async with deadline_engine.connect() as conn:
            assert await conn.scalar(text("select 1")) == 1
    finally:
        await asyncio.gather(*(conn.close() for conn in held))
    assert deadline_engine.pool.checkedout() == 0


async def test_postgres_cancelled_query_drains_native_timeout_and_returns_checkout(deadline_engine):
    from app.services.conversation import finalization_worker as w

    started = asyncio.Event()

    async def query():
        async with w._session(async_sessionmaker(deadline_engine)) as db:
            await db.scalar(text("SELECT 1"))
            started.set()
            await db.execute(text("SELECT pg_sleep(5)"))

    task = asyncio.create_task(query())
    await asyncio.wait_for(started.wait(), 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 1)
    assert deadline_engine.pool.checkedout() == 0


@pytest_asyncio.fixture
async def split_pool(deadline_engine):
    """Three real connections split two foreground and one background."""
    budget = DbWorkBudget(foreground=2, background=1)
    budgets.install(budget)
    try:
        yield budget, async_sessionmaker(deadline_engine, expire_on_commit=False)
    finally:
        budgets.install(None)


async def held_session(factory, role, ready, release):
    async with budgets.db_work_session(role, factory) as db:
        await db.execute(text("SELECT 1"))
        ready.release()
        await release.wait()


async def test_a_saturated_background_share_never_blocks_a_request(split_pool):
    budget, factory = split_pool
    ready, release = asyncio.Semaphore(0), asyncio.Event()
    workers = [
        asyncio.create_task(held_session(factory, "background", ready, release))
        for _ in range(budget.limits["background"])
    ]
    for _ in workers:
        await ready.acquire()

    async with asyncio.timeout(5):
        async with budgets.db_work_session("foreground", factory) as db:
            assert await db.scalar(text("SELECT 1")) == 1

    release.set()
    await asyncio.gather(*workers)
    assert budget.active == {"foreground": 0, "background": 0}


async def test_a_saturated_request_share_never_blocks_the_worker(split_pool):
    budget, factory = split_pool
    ready, release = asyncio.Semaphore(0), asyncio.Event()
    requests = [
        asyncio.create_task(held_session(factory, "foreground", ready, release))
        for _ in range(budget.limits["foreground"])
    ]
    for _ in requests:
        await ready.acquire()

    async with asyncio.timeout(5):
        async with budgets.db_work_session("background", factory) as db:
            assert await db.scalar(text("SELECT 1")) == 1

    release.set()
    await asyncio.gather(*requests)
    assert budget.max_observed["foreground"] == budget.limits["foreground"]
    assert budget.max_observed["background"] == 1


async def test_a_worker_waiting_on_http_holds_no_connection_and_no_permit(split_pool):
    """The DB stage ends before the remote call; only the fixed task remains."""
    budget, factory = split_pool
    response = asyncio.Event()

    async def work():
        async with budgets.db_work_session("background", factory) as db:
            await db.execute(text("SELECT 1"))
        await response.wait()  # the remote call happens outside the DB stage
        async with budgets.db_work_session("background", factory) as db:
            await db.execute(text("SELECT 1"))

    task = asyncio.create_task(work())
    while budget.max_observed["background"] == 0:
        await asyncio.sleep(0)
    await asyncio.sleep(0.05)

    assert budget.active["background"] == 0
    assert deadline_pool_checkedout(factory) == 0
    response.set()
    await task
    assert budget.active["background"] == 0


def deadline_pool_checkedout(factory):
    return factory.kw["bind"].pool.checkedout()


async def test_a_cancelled_statement_returns_its_permit_and_its_connection(split_pool):
    budget, factory = split_pool
    started = asyncio.Event()

    async def work():
        async with budgets.db_work_session("background", factory) as db:
            started.set()
            await db.execute(text("SELECT pg_sleep(30)"))

    task = asyncio.create_task(work())
    await started.wait()
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises((asyncio.CancelledError, Exception)):
        await task

    assert budget.active["background"] == 0
    assert deadline_pool_checkedout(factory) == 0


class GatedCleanupSession:
    """A real session whose cleanup is held open long enough to cancel again.

    Everything else is the genuine AsyncSession, so the statement, its native
    cancellation and the pool's checkin are all real. Only the moment cleanup
    finishes is under the test's control, which is what makes the second
    cancellation land inside the cleanup instead of near it. Both legs are gated
    because a cancelled body goes straight to invalidate and never calls close.
    """

    def __init__(self, session):
        self._session = session
        self.cleanup_started = asyncio.Event()
        self.allow_cleanup = asyncio.Event()

    def __getattr__(self, name):
        return getattr(self._session, name)

    async def _gate(self):
        self.cleanup_started.set()
        await self.allow_cleanup.wait()

    async def close(self):
        await self._gate()
        await self._session.close()

    async def invalidate(self):
        await self._gate()
        await self._session.invalidate()


async def test_a_cancelled_statement_checks_the_connection_in_before_the_permit(split_pool):
    """Order, not just the end state: the pool gets the connection back first.

    Cancelling once is not enough to show the defect, because the first
    cancellation has already been delivered by the time cleanup starts. The
    second cancellation is the one that used to let the owner leave while the
    driver still held the connection, so the permit came back first.
    """
    budget, factory = split_pool
    engine = factory.kw["bind"]
    permits_at_checkin = []
    sessions = []

    def record(*_):
        permits_at_checkin.append(budget.active["background"])

    def gated():
        sessions.append(GatedCleanupSession(factory()))
        return sessions[-1]

    event.listen(engine.sync_engine, "checkin", record)
    started = asyncio.Event()

    async def work():
        async with budgets.db_work_session("background", gated) as db:
            started.set()
            await db.execute(text("SELECT pg_sleep(30)"))

    try:
        task = asyncio.create_task(work())
        await asyncio.wait_for(started.wait(), 2)
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.wait_for(sessions[0].cleanup_started.wait(), 2)

        task.cancel()
        for _ in range(20):
            await asyncio.sleep(0)

        assert not task.done(), "the owner left while its cleanup was still running"
        assert budget.active["background"] == 1, "the permit came back during cleanup"
        # The cancelled statement already discarded its physical connection, so
        # what the checkin listener recorded above is the ordering that matters:
        # the permit was still held at that moment.
        assert permits_at_checkin == [1], permits_at_checkin

        sessions[0].allow_cleanup.set()
        with pytest.raises(BaseException):
            await asyncio.wait_for(task, 5)
    finally:
        event.remove(engine.sync_engine, "checkin", record)
        # The work task may die before the gated session exists; releasing a
        # session that was never built would mask the real failure.
        if sessions:
            sessions[0].allow_cleanup.set()

    assert permits_at_checkin, "the connection never returned to the pool"
    assert all(held == 1 for held in permits_at_checkin), (
        "the permit was returned before the connection was checked in: "
        f"{permits_at_checkin}"
    )
    assert budget.active["background"] == 0
    assert deadline_pool_checkedout(factory) == 0
