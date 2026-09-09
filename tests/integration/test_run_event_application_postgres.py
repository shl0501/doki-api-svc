"""Independent PostgreSQL sessions verify receipt/effect serialization."""
import asyncio

from sqlalchemy import select

from app.models import ChattingHistory
from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt
from app.services.character.chat_svc_events import RunEventV1
from app.services.conversation.run_event_application import apply_run_event, ApplyOutcome
from tests.integration.test_call_finalization_postgres import pg_factory
from tests.test_run_event_application import seed_event


async def test_twenty_independent_receipt_transactions_have_one_effect(pg_factory):
    _, data = await seed_event(pg_factory)
    event = RunEventV1.parse(data)
    async def apply():
        async with pg_factory() as db:
            result = await apply_run_event(db, event)
            await db.commit()
            return result
    results = await asyncio.gather(*(apply() for _ in range(20)))
    assert results.count(ApplyOutcome.APPLIED) == 1
    assert results.count(ApplyOutcome.DUPLICATE) == 19
    async with pg_factory() as db:
        assert len(list(await db.scalars(select(ChattingHistory)))) == 3
        assert len(list(await db.scalars(select(ChatRunEventReceipt)))) == 1


async def test_receipt_migration_roundtrip_and_used_table_downgrade_guard(pg_factory):
    import runpy
    import pytest
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from pathlib import Path
    migration = runpy.run_path(str(Path(__file__).parents[2] / 'alembic/versions/067_chat_run_event_receipts.py'))
    def apply(connection, name):
        with Operations.context(MigrationContext.configure(connection)):
            migration[name]()
    async with pg_factory.kw['bind'].begin() as conn:
        await conn.run_sync(lambda connection: apply(connection, 'downgrade'))
        await conn.run_sync(lambda connection: apply(connection, 'upgrade'))
    _, payload = await seed_event(pg_factory)
    async with pg_factory() as db:
        await apply_run_event(db, RunEventV1.parse(payload))
        await db.commit()
    with pytest.raises(RuntimeError, match='retain run event receipt identities'):
        async with pg_factory.kw['bind'].begin() as conn:
            await conn.run_sync(lambda connection: apply(connection, 'downgrade'))

async def test_committed_failure_marker_migration_and_atomic_rollback(pg_factory):
    import runpy
    import pytest
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from pathlib import Path
    from app.models import ChatStreamTurn
    from tests.test_run_event_application import signed
    migration = runpy.run_path(str(Path(__file__).parents[2] / 'alembic/versions/068_committed_turn_marker.py'))
    def apply(connection, name):
        with Operations.context(MigrationContext.configure(connection)):
            migration[name]()
    async with pg_factory.kw['bind'].begin() as conn:
        await conn.run_sync(lambda connection: apply(connection, 'downgrade'))
        await conn.run_sync(lambda connection: apply(connection, 'upgrade'))
    turn_id, payload = await seed_event(pg_factory)
    payload.update(outcome='FAILED', errorCode='POST_COMMIT_FAILURE', retryable=True, committedTurnNo=1)
    event = RunEventV1.parse(signed(payload))
    async with pg_factory() as db:
        assert await apply_run_event(db, event) == ApplyOutcome.APPLIED
        await db.rollback()
    async with pg_factory() as db:
        assert (await db.get(ChatStreamTurn, turn_id)).committed_turn_no is None
        assert not list(await db.scalars(select(ChattingHistory)))
        assert await db.get(ChatRunEventReceipt, payload['eventId']) is None
        assert await apply_run_event(db, event) == ApplyOutcome.APPLIED
        await db.commit()
    with pytest.raises(RuntimeError, match='retain committed dialogue retry fences'):
        async with pg_factory.kw['bind'].begin() as conn:
            await conn.run_sync(lambda connection: apply(connection, 'downgrade'))

async def test_lost_accepted_receipt_recovery_serializes_and_preserves_one_history(pg_factory):
    from tests.test_run_event_recovery import lost_acceptance
    from app.services.conversation.run_event_recovery import recover_event
    from app.models import ChatStreamTurn
    turn_id, data, manifest = await lost_acceptance(pg_factory)
    event = RunEventV1.parse(data)
    assert all(await asyncio.gather(*(recover_event(pg_factory, event, manifest) for _ in range(20))))
    async with pg_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert (turn.generation_job_id, turn.generation_attempt, turn.status) == ('job-1', 1, 'completed')
        assert len(list(await db.scalars(select(ChattingHistory)))) == 3
        assert len(list(await db.scalars(select(ChatRunEventReceipt)))) == 1
