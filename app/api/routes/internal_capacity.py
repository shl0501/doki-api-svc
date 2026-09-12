"""Authenticated, payload-free process capacity observations."""
import os
from datetime import UTC, datetime

from fastapi import APIRouter, Header, Request

from app.api.routes.internal_chat_stream import _require_internal_token
from app.config import get_settings
from app.db.session import engine
from app.services.common.capacity_metrics import capacity_snapshot
from app.services.common import provider_capacity
from app.services.conversation import finalization_worker

router = APIRouter()


@router.get('/internal/capacity', include_in_schema=False)
async def read_capacity(request: Request, x_rqc_internal_token: str | None = Header(default=None)):
    _require_internal_token(x_rqc_internal_token)
    settings = get_settings()
    state = request.app.state
    fleet = getattr(state, 'fleet_budget', None) or {}
    role = settings.api_process_role
    snapshot = capacity_snapshot(
        role=role, process_id=os.getpid(),
        group_name=fleet.get('process_group'), manifest_version=fleet.get('manifest_version'),
        stream_capacity=getattr(state, 'chat_stream_capacity', None),
        worker=getattr(state, 'call_finalization_worker', None),
        rest_budgets=getattr(state, 'capacity_budgets', None),
        control_budget=finalization_worker.control_budget() if role != 'http' else None,
        provider_budget=provider_capacity._budget if role != 'control' else None,
        db_pool=engine.pool,
    )
    from app.services.conversation.completion_diagnostics import snapshot as pending_snapshot
    from app.services.conversation.receipt_diagnostics import snapshot as receipt_snapshot
    from app.services.conversation.completion_phase_diagnostics import snapshot as completion_snapshot
    return snapshot | {"completion_phases": completion_snapshot(), "receipt_phases": receipt_snapshot(), "completion_pending": pending_snapshot(), "observed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z")}
