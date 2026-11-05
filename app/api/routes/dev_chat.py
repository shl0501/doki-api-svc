from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from app.api.deps import get_member_id_allow_dev
from app.api.schemas.dev_chat import DevChatStreamRequest
from app.config import get_settings
from app.services.chat_stream.upstream import (
    ChatStreamUnavailable,
    ChatSvcUpstream,
    raw_proxy_response,
)


def require_debug() -> None:
    """DEBUG 가 꺼져 있으면 404. 라우터 단에서 다시 확인한다."""
    if not get_settings().debug:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)


router = APIRouter(
    prefix="/api/v1/dev/chat",
    tags=["dev-chat"],
    dependencies=[Depends(require_debug)],
)


def _shared_upstream(request: Request) -> ChatSvcUpstream:
    return request.app.state.chat_stream_upstream


@router.post("/runs/{run_id}/messages:stream")
async def stream_message(
    request: Request,
    run_id: str,
    body: DevChatStreamRequest,
    member_id: int = Depends(get_member_id_allow_dev),
):
    try:
        upstream = await _shared_upstream(request).open_message(
            member_id=member_id,
            run_id=run_id,
            user_message=body.user_message,
            client_message_id=body.client_message_id,
            tts_client_id=body.tts_client_id,
            observation=body.observation,
        )
    except ChatStreamUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="chat-svc stream unavailable",
        ) from exc
    return raw_proxy_response(upstream)


@router.get("/runs/{run_id}/events")
async def stream_events(
    request: Request,
    run_id: str,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    member_id: int = Depends(get_member_id_allow_dev),
):
    try:
        upstream = await _shared_upstream(request).open_events(
            member_id=member_id,
            run_id=run_id,
            last_event_id=last_event_id,
        )
    except ChatStreamUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="chat-svc stream unavailable",
        ) from exc
    return raw_proxy_response(upstream)
