from typing import Annotated

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_member_id_allow_dev, get_required_member_id
from app.api.schemas.conversation import (
    CallResponse,
    ChatPhoto,
    ConversationListResponse,
    ConversationRow,
    MessageItem,
    MessageListResponse,
    ReplyItem,
    SendMessageRequest,
    SendMessageResponse,
)
from app.db.session import get_db
from app.services.common.cursor import decode_cursor
from app.services.conversation import end_call, list_conversations, list_messages, start_call
from app.services.conversation.service import photos_for_messages
from app.services.character_chat.planner import TurnPlanner
from app.services.character_chat.service import (
    get_chat_llm_client,
    get_turn_planner,
    send_message,
)

router = APIRouter(prefix="/api/v1", tags=["conversations"])


@router.get("/conversations", response_model=ConversationListResponse)
async def conversations(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await list_conversations(db, member_id)
    return ConversationListResponse(conversations=[ConversationRow(**r) for r in rows])


@router.get("/conversations/{character_id}/messages", response_model=MessageListResponse)
async def messages(
    character_id: int,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    rows, next_cursor = await list_messages(
        db, member_id=member_id, character_id=character_id, limit=limit, cursor_id=cursor_id
    )
    photos = await photos_for_messages(db, rows, member_id=member_id)
    items = [
        MessageItem(
            id=m.id,
            role=m.sender_type,
            message_type=m.message_type,
            content=m.content,
            call_id=m.video_chatting_id,
            created_at=m.created_at,
            photo=(
                ChatPhoto(message_id=m.id, **photos[m.id]) if m.id in photos else None
            ),
        )
        for m in rows
    ]
    return MessageListResponse(messages=items, next_cursor=next_cursor)


@router.post(
    "/conversations/{character_id}/calls",
    response_model=CallResponse,
    status_code=status.HTTP_201_CREATED,
)
async def start(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    call = await start_call(db, member_id=member_id, character_id=character_id)
    await db.commit()
    return CallResponse(call_id=call.id, status=call.status, started_at=call.started_at)


@router.post("/calls/{call_id}/end", response_model=CallResponse)
async def end(
    call_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    call = await end_call(db, member_id=member_id, call_id=call_id)
    await db.commit()
    return CallResponse(
        call_id=call.id, status=call.status, started_at=call.started_at, ended_at=call.ended_at
    )


@router.post(
    "/conversations/{character_ref}/messages",
    response_model=SendMessageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def send_conversation_message(
    character_ref: str,
    request: SendMessageRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_member_id_allow_dev),
    chat_client=Depends(get_chat_llm_client),
    planner: TurnPlanner = Depends(get_turn_planner),
):
    result = await send_message(
        db,
        member_id=member_id,
        character_ref=character_ref,
        message=request.message,
        stage=request.stage,
        chat_client=chat_client,
        planner=planner,
    )
    await db.commit()
    return SendMessageResponse(
        replies=[
            ReplyItem(message_id=segment.message_id, reply=segment.content)
            for segment in result.replies
        ],
        room_id=result.room_id,
        model=result.model,
        playback=result.playback,
        audio_url=result.audio_url,
        # 서비스가 돌려주는 dict 에는 선택에만 쓰는 키(media_id·scenario 등)도 들어 있어서
        # 계약에 나갈 필드만 골라 담는다.
        photo=(
            ChatPhoto(
                message_id=result.photo["message_id"],
                photo_id=result.photo["photo_id"],
                url=result.photo["url"],
                title=result.photo["title"],
                locked=result.photo["locked"],
                unlock_cost=result.photo["unlock_cost"],
            )
            if result.photo
            else None
        ),
    )
