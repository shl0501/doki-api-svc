from app.api.deps import get_clients
from fastapi import APIRouter, Depends, Header, Request

from app.api.deps import get_member_id_allow_dev
from app.api.schemas.dev_chat import DevChatStreamRequest
from app.config import get_settings
from app.services.chat_stream.errors import DevChatDisabled
from app.services.chat_stream.upstream import (
    ChatSvcUpstream,
    open_dev_stream,
    raw_proxy_response,
)


def require_debug() -> None:
    """DEBUG 가 꺼져 있으면 404. 라우터 단에서 다시 확인한다."""
    if not get_settings().debug:
        raise DevChatDisabled()


router = APIRouter(
    prefix="/api/v1/dev/chat",
    tags=["dev-chat"],
    dependencies=[Depends(require_debug)],
)


def _shared_upstream(request: Request) -> ChatSvcUpstream:
    return get_clients(request).chat_stream


@router.post("/runs/{run_id}/messages:stream")
async def stream_message(
    request: Request,
    run_id: str,
    body: DevChatStreamRequest,
    member_id: int = Depends(get_member_id_allow_dev),
):
    upstream = await open_dev_stream(
        _shared_upstream(request).open_message(
            member_id=member_id,
            run_id=run_id,
            user_message=body.user_message,
            client_message_id=body.client_message_id,
            tts_client_id=body.tts_client_id,
            observation=body.observation,
        )
    )
    return raw_proxy_response(upstream)


@router.get("/runs/{run_id}/events")
async def stream_events(
    request: Request,
    run_id: str,
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    member_id: int = Depends(get_member_id_allow_dev),
):
    upstream = await open_dev_stream(
        _shared_upstream(request).open_events(
            member_id=member_id,
            run_id=run_id,
            last_event_id=last_event_id,
        )
    )
    return raw_proxy_response(upstream)
