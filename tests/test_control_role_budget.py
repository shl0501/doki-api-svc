"""Process roles never turn HTTP replica growth into durable poller growth."""
import asyncio

import pytest
from pydantic import ValidationError

from app.config import Settings
from app.services.conversation.finalization_worker import FinalizationWorker
from tests.chat_clients import make_chat


def test_role_default_and_validation():
    assert Settings(_env_file=None).api_process_role == 'combined'
    for role in ('http', 'control', 'combined'):
        assert Settings(_env_file=None, api_process_role=role).api_process_role == role
    with pytest.raises(ValidationError):
        Settings(_env_file=None, api_process_role='worker')


@pytest.mark.asyncio
@pytest.mark.parametrize('http_replicas', [1, 2, 4])
async def test_http_replicas_add_observers_but_zero_control_pollers(monkeypatch, http_replicas):
    from app.services.conversation import finalization_worker as module
    from app.services.conversation import finalization_lifecycle, run_event_consumer, event_driven_recovery
    from types import SimpleNamespace
    calls = []

    def loop(name):
        async def run(*args, **kwargs):
            calls.append(name)
            await asyncio.Event().wait()
        return run

    monkeypatch.setattr(module, 'get_settings', lambda: SimpleNamespace(
        call_finalization_concurrency=2,
        finalization_idle_sweep_enabled=False,
        stale_call_sweep_enabled=False,
    ))
    monkeypatch.setattr(FinalizationWorker, '_observe_changes', loop('observer'))
    monkeypatch.setattr(FinalizationWorker, '_consume', loop('finalization'))
    monkeypatch.setattr(finalization_lifecycle, 'consume_completions', loop('completion'))
    monkeypatch.setattr(run_event_consumer, 'consume_events', loop('receipt'))
    monkeypatch.setattr(run_event_consumer, 'consume_event_acks', loop('receipt_ack'), raising=False)
    monkeypatch.setattr(finalization_lifecycle, 'consume_completion_acks', loop('completion_ack'), raising=False)
    monkeypatch.setattr(event_driven_recovery, 'consume_recovery', loop('recovery'))
    workers = [FinalizationWorker(SimpleNamespace(kw={"bind": object()}), make_chat(), control_enabled=False) for _ in range(http_replicas)]
    workers.append(FinalizationWorker(SimpleNamespace(kw={"bind": object()}), make_chat(), control_enabled=True, observers_enabled=False))
    for worker in workers:
        worker.start()
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert calls.count('observer') == http_replicas
    assert calls.count('finalization') == 2
    assert calls.count('completion') == 2
    assert calls.count('receipt') == calls.count('recovery') == 1
    assert calls.count('receipt_ack') == calls.count('completion_ack') == 1
    for worker in workers:
        await worker.stop()
        assert worker._task is None
    assert not module._workers


@pytest.mark.asyncio
async def test_http_observer_sees_external_commit_without_control_work(db_session_factory, monkeypatch):
    from app.services.conversation import finalization_worker as module
    from tests.services.test_call_finalization import seed
    from app.models import ChatRunFinalization
    async with db_session_factory() as db:
        finalization, identity, call = await seed(db)
        await finalization.request_run(db, run_id=identity.run_id, force=True)
        await db.commit()
    async def forbidden(*args, **kwargs):
        raise AssertionError('HTTP role must never claim durable work')
    monkeypatch.setattr(module, 'run_one_due', forbidden)
    worker = FinalizationWorker(db_session_factory, make_chat(), poll_seconds=0.005, control_enabled=False)
    worker.start()
    try:
        async with worker.observe(identity.run_id) as observation:
            await asyncio.wait_for(observation.changed.wait(), 1)
            changed = observation.changed
            async with db_session_factory() as db:
                row = await db.get(ChatRunFinalization, identity.run_id)
                row.request_version += 1
                await db.commit()
            await asyncio.wait_for(changed.wait(), 1)
        assert not worker.observations
        assert worker._observer_count == 0
    finally:
        await worker.stop()


@pytest.mark.parametrize('role', ['http', 'control', 'combined'])
def test_lifespan_role_wiring_and_control_routes(monkeypatch, role):
    from fastapi.testclient import TestClient
    from tests.test_chat_stream_lifespan import _install_lifecycle_doubles
    import app.main as main
    events, constructed = [], []
    settings = _install_lifecycle_doubles(monkeypatch, events)
    settings.api_process_role = role
    import json
    from tests.test_fleet_startup import manifest
    settings.api_fleet_budget_manifest = json.dumps(manifest(settings))
    settings.api_fleet_process_group = "local"
    class Worker:
        def __init__(self, *args, **kwargs):
            constructed.append(kwargs)
        def start(self):
            events.append('worker.start')
        async def stop(self):
            events.append('worker.stop')
    monkeypatch.setattr(main, 'FinalizationWorker', Worker)
    app = main.create_app()
    with TestClient(app):
        clients = app.state.clients
        assert constructed[0]['control_enabled'] == (role != 'http')
        assert constructed[0]['observers_enabled'] == (role != 'control')
        paths = set(app.openapi()["paths"])
        assert '/health' in paths
        if role == 'control':
            assert paths <= {'/health', '/health3', '/docs', '/docs/oauth2-redirect', '/redoc', '/openapi.json'}
            # 대화 스트림을 받지 않는 역할은 SSE 풀을 열지 않는다.
            assert clients.chat_stream is None
        else:
            assert clients.chat_stream is not None
    assert clients.chat.lookup._client.is_closed
    assert events.index('worker.stop') < events.index('clients.close')
    assert events.index('worker.stop') < events.index('engine.dispose')


@pytest.mark.parametrize('role', ['control', 'combined'])
@pytest.mark.parametrize('pool,overflow', [(5, 2), (7, 0)])
def test_fixed_loops_are_bounded_by_their_task_budget_not_one_connection_each(
    role, pool, overflow
):
    """A fixed loop holds a connection only during its DB stage.

    The old rule demanded one pool slot per dispatcher, receiver, recovery,
    events and ACK loop. The database share is now its own budget, so the loops
    are bounded by their fixed task count, and the only remaining requirement is
    that the background ceiling stays below the pool total so requests can still
    use that pool. Nothing here is reserved for either side.
    """
    from app.services.common.db_work_budget import background_limit

    settings = Settings(_env_file=None, api_process_role=role,
                        call_finalization_concurrency=2,
                        db_pool_size=pool, db_max_overflow=overflow)
    if role == 'control':
        # A control process serves no request, so there is no second role to
        # protect and the pool itself is the only ceiling.
        assert background_limit(settings) == pool + overflow
    else:
        assert background_limit(settings) == settings.db_background_max_connections
        assert background_limit(settings) < pool + overflow
    http = Settings(_env_file=None, api_process_role='http',
                    call_finalization_concurrency=2,
                    db_pool_size=pool, db_max_overflow=overflow)
    assert background_limit(http) == pool + overflow


@pytest.mark.parametrize('background', [0, 15, 16])
def test_a_mixed_process_must_leave_both_roles_a_share(background):
    with pytest.raises(ValidationError, match='DB_BACKGROUND_MAX_CONNECTIONS'):
        Settings(_env_file=None, api_process_role='combined',
                 db_pool_size=5, db_max_overflow=10,
                 db_background_max_connections=background)
