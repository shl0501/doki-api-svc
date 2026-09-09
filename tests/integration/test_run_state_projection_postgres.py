import asyncio
import runpy
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.models import ChatStreamTurn
from app.models.chatting.chat_run_control_projection import ChatRunControlProjection
from app.services.character.chat_svc_events import RunEventV1
from app.services.conversation.run_event_application import ApplyOutcome, apply_run_event
from tests.integration.test_call_finalization_postgres import pg_factory
from tests.test_run_event_application import seed_event
from tests.test_run_state_projection import state_event


async def test_twenty_concurrent_state_versions_leave_only_latest_snapshot(pg_factory):
    _, base = await seed_event(pg_factory)
    async def apply(version):
        async with pg_factory() as db:
            result = await apply_run_event(db, state_event(base, version=version, used=version))
            await db.commit()
            return result
    assert all(result == ApplyOutcome.APPLIED for result in await asyncio.gather(*(apply(v) for v in range(1, 21))))
    async with pg_factory() as db:
        row = await db.get(ChatRunControlProjection, base['runId'])
        assert row.state_version == 20 and row.used_turns == 20 and row.applied_through_turn == 0


async def test_projection_migration_is_ddl_only_and_recovery_backfills_exact_receipts(pg_factory):
    turn_id, base = await seed_event(pg_factory)
    async with pg_factory() as db:
        await apply_run_event(db, RunEventV1.parse(base))
        await db.flush()
        (await db.get(ChatStreamTurn, turn_id)).committed_turn_no = None
        await db.commit()
    migration = runpy.run_path(str(Path(__file__).parents[2] / 'alembic/versions/069_run_control_projection.py'))
    def apply(connection, name):
        with Operations.context(MigrationContext.configure(connection)):
            migration[name]()
    async with pg_factory.kw['bind'].begin() as conn:
        await conn.run_sync(lambda connection: apply(connection, 'downgrade'))
        await conn.run_sync(lambda connection: apply(connection, 'upgrade'))
    async with pg_factory() as db:
        from app.services.conversation.run_marker_recovery import backfill_committed_markers
        assert (await db.get(ChatStreamTurn, turn_id)).committed_turn_no is None
        assert (await backfill_committed_markers(db, base['runId'], limit=1))[0] == 1
        assert (await db.get(ChatStreamTurn, turn_id)).committed_turn_no == 1
        await apply_run_event(db, state_event(base))
        await db.commit()
    with pytest.raises(RuntimeError, match='retain canonical run state'):
        async with pg_factory.kw['bind'].begin() as conn:
            await conn.run_sync(lambda connection: apply(connection, 'downgrade'))
