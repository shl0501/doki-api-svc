import httpx
import pytest
from fastapi import FastAPI

from app.config import get_settings
from app.services.chat_stream.capacity import StreamCapacity
from app.services.common.capacity import CapacityBudgets


@pytest.mark.parametrize('token,status', [(None,401), ('wrong',401), ('local-metrics',200)])
async def test_capacity_requires_internal_token_and_reads_existing_resources(monkeypatch, token, status):
    from app.api.routes.internal_capacity import router
    settings = get_settings().model_copy(update={'chat_svc_internal_token':'local-metrics'})
    monkeypatch.setattr('app.api.routes.internal_chat_stream.get_settings', lambda: settings)
    monkeypatch.setattr('app.api.routes.internal_capacity.get_settings', lambda: settings)
    app = FastAPI()
    app.include_router(router)
    app.state.chat_stream_capacity = StreamCapacity(2, binding_wait_limit=1)
    app.state.capacity_budgets = CapacityBudgets()
    app.state.fleet_budget = None
    lease = await app.state.chat_stream_capacity.acquire_request()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://local') as client:
        response = await client.get('/internal/capacity', headers={'X-RQC-Internal-Token':token} if token else {})
    assert response.status_code == status
    if status == 200:
        body = response.json()
        assert body['stream']['preparing_requests'] == 1
        assert body['rest']['short']['active'] == 0
        assert body['db_checkout_wait_ms'] is None
        assert body['process_id'] > 0
        assert body['observed_at'].endswith('Z')
        assert set(body['completion_phases']) == {'counters', 'recent'}
        assert len(body['completion_phases']['recent']) <= 64
        assert set(body['receipt_phases']) == {'counters', 'recent'}
        assert len(body['receipt_phases']['recent']) <= 64
    await lease.aclose()


@pytest.mark.parametrize('reserved', [False, True])
async def test_protected_control_partitions_match_aggregate(monkeypatch, reserved):
    from app.api.routes.internal_capacity import router
    from app.services.common.capacity import BoundedBudget, ReceiptReservedBudget
    settings = get_settings().model_copy(update={'chat_svc_internal_token':'local-metrics', 'api_process_role':'control'})
    monkeypatch.setattr('app.api.routes.internal_chat_stream.get_settings', lambda: settings)
    monkeypatch.setattr('app.api.routes.internal_capacity.get_settings', lambda: settings)
    budget = (ReceiptReservedBudget if reserved else BoundedBudget)(4, max_waiters=4, wait_seconds=1)
    monkeypatch.setattr('app.services.conversation.finalization_worker.execution_lane', budget)
    app = FastAPI()
    app.include_router(router)
    async with budget.permit(), budget.receipt_permit():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url='http://local') as client:
            response = await client.get('/internal/capacity', headers={'X-RQC-Internal-Token':'local-metrics'})
        control = response.json()['control']
        assert control['active'] == 2 and control['limit'] == 4
        if reserved:
            assert control['partitions'] == {'normal':{'limit':3,'active':1,'waiting':0}, 'receipt':{'limit':1,'active':1,'waiting':0}}
            for field in ('limit','active','waiting'):
                assert sum(p[field] for p in control['partitions'].values()) == control[field]
        else:
            assert 'partitions' not in control
