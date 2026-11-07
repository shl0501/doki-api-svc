import asyncio
import runpy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import select

from app.models import ChatStreamTurn, ChattingHistory
from app.services.character.chat_svc_events import RunEventV1
from app.services.conversation import event_driven_recovery as recovery
from tests.integration.test_call_finalization_postgres import pg_factory
from tests.test_run_event_application import seed_event
from tests.chat_clients import make_chat


async def test_twenty_recovery_claimers_own_one_lease_and_stale_result_cannot_clear_successor(pg_factory):
    turn_id, _ = await seed_event(pg_factory)
    claims = await asyncio.gather(*(recovery._claim(pg_factory, 1) for _ in range(20)))
    assert sum(len(batch) for batch in claims) == 1
    old = next(batch[0] for batch in claims if batch)
    async with pg_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.reconcile_available_at = datetime.now(UTC)-timedelta(seconds=1)
        turn.reconcile_lease_until = turn.reconcile_available_at
        await db.commit()
    new = (await recovery._claim(pg_factory, 1, owned_only=True))[0]
    await recovery._defer(pg_factory, old, 'STALE', quarantine=True)
    async with pg_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.reconcile_claim_token == new.reconcile_claim_token
        assert turn.reconcile_quarantined_at is None


async def test_apply_database_failure_retains_no_partial_history_and_recovers_after_lease(pg_factory, monkeypatch):
    from app.services.conversation import run_event_application as application
    turn_id, event = await seed_event(pg_factory)
    monkeypatch.setattr(recovery.transport, 'recover_generations', AsyncMock(return_value=[(RunEventV1.parse(event), None)]))
    original = application._insert_output_ready_history
    monkeypatch.setattr(application, '_insert_output_ready_history', AsyncMock(side_effect=RuntimeError('apply failure')))
    with pytest.raises(RuntimeError, match='apply failure'):
        await recovery.recover_due_turns(make_chat(), pg_factory)
    async with pg_factory() as db:
        assert not list(await db.scalars(select(ChattingHistory)))
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == 'streaming' and turn.recovery_owner_version == 1
        turn.reconcile_available_at = datetime.now(UTC)-timedelta(seconds=1)
        turn.reconcile_lease_until = turn.reconcile_available_at
        await db.commit()
    monkeypatch.setattr(application, '_insert_output_ready_history', original)
    assert await recovery.recover_due_turns(make_chat(), pg_factory, owned_only=True) == 1
    async with pg_factory() as db:
        assert len(list(await db.scalars(select(ChattingHistory)))) == 3
        assert (await db.get(ChatStreamTurn, turn_id)).status == 'completed'


async def test_recovery_migration_is_additive_and_refuses_discarding_owned_work(pg_factory):
    migration = runpy.run_path(str(Path(__file__).parents[2]/'alembic/versions/074_generation_recovery_due.py'))
    def apply(conn, action):
        with Operations.context(MigrationContext.configure(conn)):
            migration[action]()
    async with pg_factory.kw['bind'].begin() as conn:
        await conn.run_sync(lambda conn: apply(conn, 'downgrade'))
        await conn.run_sync(lambda conn: apply(conn, 'upgrade'))
    await seed_event(pg_factory)
    assert len(await recovery._claim(pg_factory, 1)) == 1
    with pytest.raises(RuntimeError, match='retain generation recovery'):
        async with pg_factory.kw['bind'].begin() as conn:
            await conn.run_sync(lambda conn: apply(conn, 'downgrade'))


async def test_migration_held_writer_fails_promptly_and_clean_retry_succeeds(pg_factory):
    from sqlalchemy import text
    from sqlalchemy.exc import DBAPIError
    migration = runpy.run_path(str(Path(__file__).parents[2]/'alembic/versions/074_generation_recovery_due.py'))
    def apply(conn, action):
        with Operations.context(MigrationContext.configure(conn)):
            migration[action]()
    await seed_event(pg_factory)
    engine = pg_factory.kw['bind']
    async with engine.begin() as conn:
        await conn.run_sync(lambda conn: apply(conn, 'downgrade'))
    async with engine.begin() as writer:
        await writer.execute(text('UPDATE chat_stream_turn SET updated_at=updated_at'))
        with pytest.raises(DBAPIError):
            async with asyncio.timeout(2):
                async with engine.begin() as conn:
                    await conn.run_sync(lambda conn: apply(conn, 'upgrade'))
    async with engine.begin() as conn:
        await conn.run_sync(lambda conn: apply(conn, 'upgrade'))
        assert await conn.scalar(text("SELECT current_setting('lock_timeout')")) == '500ms'
        assert await conn.scalar(text("SELECT current_setting('statement_timeout')")) == '10s'


async def test_drained_recovery_ownership_does_not_permanently_block_downgrade(pg_factory):
    migration = runpy.run_path(str(Path(__file__).parents[2]/'alembic/versions/074_generation_recovery_due.py'))
    def apply(conn, action):
        with Operations.context(MigrationContext.configure(conn)):
            migration[action]()
    turn_id, _ = await seed_event(pg_factory)
    async with pg_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.recovery_owner_version = 1
        turn.status = 'completed'
        turn.committed_turn_no = 1
        await db.commit()
    async with pg_factory.kw['bind'].begin() as conn:
        await conn.run_sync(lambda conn: apply(conn, 'downgrade'))
        await conn.run_sync(lambda conn: apply(conn, 'upgrade'))
