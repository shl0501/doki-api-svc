"""확정 conversation turn의 추천 답변 조회. 대화 admission은 수행하지 않는다."""

from __future__ import annotations

from app.api.deps import get_clients
from app.clients import ExternalClients
from app.services.character.chat_svc_http import ChatSvcClients
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import JSONResponse

from app.api.routes.conversation_stream import get_stream_member_id
from app.api.schemas.reply_suggestions import ReplySuggestionsResponse
from app.config import get_settings
from app.db.session import get_db
from app.api.content_access import require_character_ref
from app.errors import DomainError
from app.services.conversation.errors import ReplySuggestionsRejected
from app.services.conversation.reply_suggestions import require_empty_body


class _NoStoreRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def wrapped(request):
            try:
                response = await handler(request)
            except (DomainError, HTTPException) as error:
                error.headers = {**(error.headers or {}), "Cache-Control": "no-store"}
                raise
            response.headers["Cache-Control"] = "no-store"
            return response

        return wrapped


router = APIRouter(
    prefix="/api/v1", tags=["conversation-suggestions"], route_class=_NoStoreRoute
)
_active = 0
_PATH = "/conversations/{character_ref}/turns/{turn_id}/reply-suggestions"


async def _handle(
    chat: ChatSvcClients,
    request: Request, character_ref: str, turn_id: str, member_id: int, db: AsyncSession
):
    global _active
    await require_character_ref(
        db, character_ref=character_ref, member_id=member_id
    )
    # 거절은 `{code, retryable}`(503 만 재시도 가능)이고 `_NoStoreRoute` 가 no-store 를 붙인다.
    if request.query_params:
        raise ReplySuggestionsRejected(422, "INVALID_REQUEST")
    if request.method == "POST":
        await require_empty_body(request.stream())
    if _active >= get_settings().chat_reply_suggestions_max_active:
        raise ReplySuggestionsRejected(503, "SUGGESTIONS_CAPACITY_EXCEEDED")
    _active += 1
    try:
        from app.services.conversation.reply_suggestions import suggestions_for_turn

        status_code, payload = await suggestions_for_turn(
            chat,
            db,
            member_id=member_id,
            character_ref=character_ref,
            turn_id=turn_id,
            method=request.method,
            enabled=get_settings().chat_reply_suggestions_enabled,
        )
        return JSONResponse(
            payload, status_code=status_code, headers={"Cache-Control": "no-store"}
        )
    finally:
        _active -= 1


@router.post(
    _PATH,
    response_model=ReplySuggestionsResponse,
    responses={202: {"model": ReplySuggestionsResponse}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {
                    "schema": {"type": "object", "additionalProperties": False}
                }
            },
        }
    },
)
async def request_suggestions(
    request: Request,
    character_ref: str,
    turn_id: str,
    member_id: int = Depends(get_stream_member_id),
    db: AsyncSession = Depends(get_db),
    clients: ExternalClients = Depends(get_clients),
):
    return await _handle(clients.chat, request, character_ref, turn_id, member_id, db)


@router.get(_PATH, response_model=ReplySuggestionsResponse)
async def get_suggestions(
    request: Request,
    character_ref: str,
    turn_id: str,
    member_id: int = Depends(get_stream_member_id),
    db: AsyncSession = Depends(get_db),
    clients: ExternalClients = Depends(get_clients),
):
    return await _handle(clients.chat, request, character_ref, turn_id, member_id, db)
