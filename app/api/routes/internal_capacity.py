"""Authenticated, payload-free process capacity observations."""
import os
from datetime import UTC, datetime

import hmac

from fastapi import APIRouter, Header, HTTPException, Request, status

from app.api.routes.internal_chat_stream import _require_internal_token
from app.config import get_settings
from app.db.session import engine
from app.services.common.capacity_metrics import capacity_snapshot
from app.services.common import provider_capacity

router = APIRouter()


def _require_ops_token(token: str | None) -> None:
    """운영 조회용 열쇠를 확인한다. 설정하지 않았으면 예전처럼 chat-svc 토큰을 받는다."""
    expected = get_settings().internal_ops_token.strip()
    if not expected:
        _require_internal_token(token)
        return
    if token is None or not hmac.compare_digest(token.strip(), expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="internal token required",
        )


@router.get('/internal/capacity', include_in_schema=False)
async def read_capacity(request: Request, x_rqc_internal_token: str | None = Header(default=None)):
    _require_ops_token(x_rqc_internal_token)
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
        # There is no control execution lane any more. The fixed consumer count
        # bounds those loops and the background DB ceiling bounds their database
        # stages, so 'control' reports null rather than a lane that is always
        # empty. db_work carries the number that still means something.
        provider_budget=provider_capacity._budget if role != 'control' else None,
        db_pool=engine.pool,
    )
    from app.services.conversation.completion_diagnostics import snapshot as pending_snapshot
    from app.services.conversation.receipt_diagnostics import snapshot as receipt_snapshot
    from app.services.conversation.completion_phase_diagnostics import snapshot as completion_snapshot
    return snapshot | {"completion_phases": completion_snapshot(), "receipt_phases": receipt_snapshot(), "completion_pending": pending_snapshot(), "observed_at": datetime.now(UTC).isoformat().replace("+00:00", "Z")}
