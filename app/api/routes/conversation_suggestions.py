"""확정 conversation turn의 추천 답변 조회. 대화 admission은 수행하지 않는다."""

from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import JSONResponse

from app.api.routes.conversation_stream import get_stream_member_id
from app.api.schemas.reply_suggestions import ReplySuggestionsResponse
from app.config import get_settings
from app.db.session import get_db
from app.api.content_access import require_character_ref


class _NoStoreRoute(APIRoute):
    def get_route_handler(self):
        handler = super().get_route_handler()

        async def wrapped(request):
            try:
                response = await handler(request)
            except HTTPException as error:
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


def _error(status: int, code: str):
    return JSONResponse(
        {"detail": {"code": code, "retryable": status == 503}},
        status_code=status,
        headers={"Cache-Control": "no-store"},
    )


async def _handle(
    request: Request, character_ref: str, turn_id: str, member_id: int, db: AsyncSession
):
    global _active
    await require_character_ref(
        db, character_ref=character_ref, member_id=member_id
    )
    if request.query_params:
        return _error(422, "INVALID_REQUEST")
    if request.method == "POST":
        try:
            raw = bytearray()
            async with asyncio.timeout(1):
                async for chunk in request.stream():
                    raw.extend(chunk)
                    if len(raw) > 1024:
                        return _error(413, "REQUEST_TOO_LARGE")
            if json.loads(raw) != {}:
                return _error(422, "INVALID_REQUEST")
        except (ValueError, UnicodeError):
            return _error(422, "INVALID_REQUEST")
        except TimeoutError:
            return _error(408, "REQUEST_TIMEOUT")
    if _active >= get_settings().chat_reply_suggestions_max_active:
        return _error(503, "SUGGESTIONS_CAPACITY_EXCEEDED")
    _active += 1
    try:
        from app.services.conversation.reply_suggestions import suggestions_for_turn

        status_code, payload = await suggestions_for_turn(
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
):
    return await _handle(request, character_ref, turn_id, member_id, db)


@router.get(_PATH, response_model=ReplySuggestionsResponse)
async def get_suggestions(
    request: Request,
    character_ref: str,
    turn_id: str,
    member_id: int = Depends(get_stream_member_id),
    db: AsyncSession = Depends(get_db),
):
    return await _handle(request, character_ref, turn_id, member_id, db)
