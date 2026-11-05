import httpx
import pytest
from fastapi import FastAPI
from app.services.observability.error_code import install_error_handlers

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
    install_error_handlers(app)
    app.include_router(router)
    app.state.chat_stream_capacity = StreamCapacity(2)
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


def test_the_control_lane_is_gone_and_background_db_work_is_what_remains():
    """No lane gates the fixed consumers, so 'control' reports null.

    Reporting an always-empty lane would read like spare capacity. The number
    that still bounds those loops' database stages is the background ceiling, and
    that is what db_work carries.
    """
    from app.services.common.capacity_metrics import capacity_snapshot
    from app.services.conversation import finalization_worker as worker

    assert not hasattr(worker, "execution_budget")
    assert not hasattr(worker, "control_budget")
    snapshot = capacity_snapshot(role="combined", process_id=1, group_name=None,
                                 manifest_version=None)
    assert snapshot["control"] is None
    assert set(snapshot["db_work"]) == {"background_db_work", "session_cleanup"}
    assert snapshot["db_work"]["background_db_work"]["limit"] == (
        get_settings().db_background_max_connections
    )
    # R04 needs a wedged close to be visible as something other than latency.
    assert snapshot["db_work"]["session_cleanup"]["close_failed"] >= 0
