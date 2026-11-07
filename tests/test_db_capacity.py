import asyncio
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.config import Settings
from tests.chat_clients import make_chat


def test_postgres_engine_has_finite_native_deadlines_without_more_connections(monkeypatch):
    from app.db import session as s

    captured = {}
    monkeypatch.setattr(s, "create_async_engine", lambda url, **options: captured.update(options))
    s.create_application_engine(Settings(_env_file=None))
    assert captured["pool_timeout"] == 2
    assert captured.get("pool_size", 5) == 5
    assert captured.get("max_overflow", 10) == 10
    assert captured["connect_args"] == {
        "timeout": 3,
        "command_timeout": 6,
        "server_settings": {"statement_timeout": "5000", "lock_timeout": "2000"},
    }


@pytest.mark.parametrize("field", [
    "db_pool_timeout_seconds", "db_connect_timeout_seconds", "db_statement_timeout_seconds",
    "db_lock_timeout_seconds", "db_command_timeout_seconds", "db_cleanup_timeout_seconds",
    "call_finalization_db_timeout_seconds",
])
@pytest.mark.parametrize("value", [0, float("inf"), float("nan")])
def test_database_deadlines_must_be_positive_and_finite(field, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: value})


@pytest.mark.parametrize("overrides", [
    {"db_lock_timeout_seconds": 6},
    {"db_statement_timeout_seconds": 7},
    {"call_finalization_db_timeout_seconds": 10},
    {"db_cleanup_timeout_seconds": 5},
    {"db_statement_timeout_seconds": 0.0001, "db_lock_timeout_seconds": 0.0001},
])
def test_database_deadline_order_and_millisecond_floor(overrides):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **overrides)


async def test_sqlite_pool_acquisition_expires_and_recovers(tmp_path):
    from app.db.session import create_application_engine

    engine = create_application_engine(
        Settings(_env_file=None, db_pool_timeout_seconds=0.02),
        url=f"sqlite+aiosqlite:///{tmp_path / 'pool.db'}",
    )
    held = []
    try:
        assert engine.pool.size() == 5
        for _ in range(15):
            held.append(await engine.connect())
        with pytest.raises(PoolTimeoutError):
            await asyncio.wait_for(engine.connect(), 0.5)
        assert engine.pool.checkedout() == 15
        await held.pop().close()
        async with engine.connect() as conn:
            assert await conn.scalar(text("select 1")) == 1
    finally:
        await asyncio.gather(*(conn.close() for conn in held))
        assert engine.pool.checkedout() == 0
        await engine.dispose()


async def test_memory_sqlite_does_not_receive_postgres_or_queue_pool_options():
    from app.db.session import create_application_engine

    engine = create_application_engine(Settings(_env_file=None), url="sqlite+aiosqlite://")
    try:
        async with engine.connect() as conn:
            assert await conn.scalar(text("select 1")) == 1
    finally:
        await engine.dispose()


def fast_database_settings(monkeypatch):
    from app.services.conversation import finalization_worker as w

    options = SimpleNamespace(call_finalization_db_timeout_seconds=0.04,
                              db_cleanup_timeout_seconds=0.02)
    monkeypatch.setattr(w, "get_settings", lambda: options)
    return w


async def test_cancelled_database_operation_has_finite_drain_and_no_detached_task(monkeypatch):
    w = fast_database_settings(monkeypatch)
    started, finished, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def stuck():
        started.set()
        try:
            await release.wait()
        finally:
            finished.set()

    task = asyncio.create_task(w._drain_database_call(stuck)())
    await started.wait()
    task.cancel()
    done, _ = await asyncio.wait({task}, timeout=0.2)
    if not done:  # Release the pre-fix owned task so red tests never hang teardown.
        release.set()
        await asyncio.gather(task, return_exceptions=True)
    assert done, "caller cancellation waited forever for a stalled DB command"
    with pytest.raises(asyncio.CancelledError):
        await task
    assert finished.is_set()


async def test_close_timeout_invalidates_and_finishes_before_session_returns(monkeypatch):
    w = fast_database_settings(monkeypatch)
    invalidated, release = asyncio.Event(), asyncio.Event()

    class StuckClose:
        async def close(self):
            await release.wait()

        async def invalidate(self):
            invalidated.set()

    async def use():
        async with w._session(StuckClose):
            pass

    task = asyncio.create_task(use())
    done, _ = await asyncio.wait({task}, timeout=0.2)
    if not done:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
    assert done, "session close has no deadline"
    with pytest.raises(TimeoutError):
        await task
    assert invalidated.is_set()


async def test_invalidation_itself_cannot_block_shutdown_indefinitely(monkeypatch):
    w = fast_database_settings(monkeypatch)
    finished = asyncio.Event()

    class StuckInvalidation:
        async def invalidate(self):
            try:
                await asyncio.Event().wait()
            finally:
                finished.set()

    with pytest.raises(TimeoutError):
        await asyncio.wait_for(w._close_session(StuckInvalidation(), interrupted=True), 0.2)
    assert finished.is_set()


@pytest.mark.parametrize("cleanup_failure", ["timeout", "error"])
async def test_body_cancellation_survives_failed_invalidation(monkeypatch, cleanup_failure):
    w = fast_database_settings(monkeypatch)
    started = asyncio.Event()

    class FailedInvalidation:
        async def invalidate(self):
            if cleanup_failure == "error":
                raise OSError("disconnected during cleanup")
            await asyncio.Event().wait()

    async def use():
        async with w._session(FailedInvalidation):
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(use())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 0.2)
    assert task.cancelled()


async def test_runner_stop_finishes_when_cancelled_claim_invalidation_times_out(monkeypatch):
    from app.services.conversation import finalization_worker as w

    options = Settings(_env_file=None).model_copy(update={
        "call_finalization_concurrency": 1,
        "call_finalization_db_timeout_seconds": 1,
        "db_cleanup_timeout_seconds": 0.02,
    })
    monkeypatch.setattr(w, "get_settings", lambda: options)
    entered = asyncio.Event()
    release_claim = asyncio.Event()
    release_cleanup = asyncio.Event()
    claims = 0
    consumers = set()

    class StuckInvalidation:
        async def invalidate(self):
            await release_cleanup.wait()

        async def close(self):
            pass

        async def commit(self):
            pass

        def get_bind(self):
            return SimpleNamespace(dialect=SimpleNamespace(name="memory"))

        async def execute(self, *args, **kwargs):
            # The candidate read the consumer makes before claiming: one due end.
            # Keyed by name so reordering DISPATCH_KINDS cannot silently make this
            # fake answer for a different kind.
            due = {"session": False, "end": True, "check": False}
            return SimpleNamespace(
                one=lambda: tuple(due[kind] for kind in w.DISPATCH_KINDS)
            )

    async def claim_due(db, **kwargs):
        nonlocal claims
        consumers.add(asyncio.current_task())
        claims += 1
        entered.set()
        await release_claim.wait()

    monkeypatch.setattr(w.f, "claim_due", claim_due)
    runner = w.FinalizationWorker(StuckInvalidation, make_chat(), poll_seconds=0.01)
    runner.start()
    await asyncio.wait_for(entered.wait(), 1)
    runner_task = runner._task
    stopping = asyncio.create_task(runner.stop())
    done, _ = await asyncio.wait({stopping}, timeout=0.2)
    if not done:  # Drain the pre-fix TaskGroup so the red run does not hang.
        release_claim.set()
        release_cleanup.set()
        for child in consumers:
            child.cancel()
        await asyncio.wait_for(stopping, 1)
    assert done, "runner swallowed cancellation after invalidation timeout and kept claiming"
    await stopping
    assert claims == 1
    assert runner_task.cancelled()
    assert runner._task is None and w._worker_for(StuckInvalidation) is None
    assert w.dispatch_in_flight.active == 0


async def test_close_timeout_returns_real_sqlite_checkout(tmp_path, monkeypatch):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    from app.db.session import create_application_engine

    w = fast_database_settings(monkeypatch)
    engine = create_application_engine(Settings(_env_file=None), url=f"sqlite+aiosqlite:///{tmp_path / 'close.db'}")

    class StuckClose(AsyncSession):
        async def close(self):
            await asyncio.Event().wait()

    factory = async_sessionmaker(engine, class_=StuckClose, expire_on_commit=False)
    try:
        with pytest.raises(TimeoutError):
            async with w._session(factory) as db:
                assert await db.scalar(text("select 1")) == 1
                assert engine.pool.checkedout() == 1
        assert engine.pool.checkedout() == 0
    finally:
        await engine.dispose()


async def test_session_deadline_bounds_repeated_short_commands(monkeypatch):
    w = fast_database_settings(monkeypatch)
    closed = asyncio.Event()

    class ShortCommands:
        async def execute(self):
            await asyncio.sleep(0.015)

        async def close(self):
            closed.set()

        invalidate = close

    async def use():
        async with w._session(ShortCommands) as db:
            for _ in range(30):
                await db.execute()

    task = asyncio.create_task(use())
    done, _ = await asyncio.wait({task}, timeout=0.2)
    if not done:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert done, "many individually short SQL commands exceeded the transaction deadline"
    with pytest.raises(TimeoutError):
        await task
    assert closed.is_set()


def test_lease_covers_claim_attempt_drain_retry_and_cleanup():
    from app.services.conversation import finalization_worker as w

    settings = Settings(_env_file=None)
    attempt = w.attempt_timeout_seconds(settings)
    operation = settings.call_finalization_db_timeout_seconds
    cleanup = 2 * settings.db_cleanup_timeout_seconds  # close then invalidate fallback
    transaction = 2 * operation + cleanup  # session deadline, current command drain
    # 244 = 241 + RUN_NOT_FOUND 확인 GET 한 번(chat_svc_timeout_seconds)
    assert attempt == 244.0
    assert w.lease_timeout_seconds(settings) >= attempt + 2 * transaction + operation + cleanup + 30
