"""Nested lifecycle helpers share a transaction lock without losing its fence."""

import pytest
from sqlalchemy import event, text

from app.services.conversation import finalization as f
from tests.integration.test_call_finalization_postgres import pg_factory as _pg_factory

pg_factory = _pg_factory
pytestmark = pytest.mark.asyncio


async def test_pair_lock_deduplicates_only_within_current_transaction(pg_factory):
    engine = pg_factory.kw["bind"]
    statements = []

    def observe(conn, cursor, statement, parameters, context, executemany):
        if "SELECT pg_advisory_xact_lock" in statement:
            statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", observe)
    try:
        async with pg_factory() as first, pg_factory() as other:
            for _ in range(5):
                await f.lock_pair(first, 71, 72)
            assert len(statements) == 1

            async def available():
                return await other.scalar(
                    text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"),
                    {"key": "71:72"},
                )

            assert await available() is False
            await first.commit()
            assert await available() is True
            await other.rollback()
            await f.lock_pair(first, 71, 72)
            assert len(statements) == 2
            assert await available() is False
            await first.rollback()
            assert await available() is True
            await other.rollback()
            await f.lock_pair(first, 71, 72)
            assert len(statements) == 3
            assert await available() is False
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", observe)


async def test_rolled_back_savepoint_does_not_cache_released_pair_lock(pg_factory):
    async with pg_factory() as first, pg_factory() as other:
        await first.begin()
        savepoint = await first.begin_nested()
        await f.lock_pair(first, 81, 82)
        await savepoint.rollback()
        assert (
            await other.scalar(
                text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"),
                {"key": "81:82"},
            )
            is True
        )
        await other.rollback()
        await f.lock_pair(first, 81, 82)
        assert (
            await other.scalar(
                text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"),
                {"key": "81:82"},
            )
            is False
        )
