from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_member_id_allow_dev, get_required_member_id
from app.api.schemas.conversation import (
    CallResponse,
    ChatPhoto,
    EndCallRequest,
    ConversationListResponse,
    ConversationRow,
    MessageItem,
    MessageListResponse,
    ReplyItem,
    SendMessageRequest,
    SendMessageResponse,
)
from app.db.session import get_db
from app.models.character.character import Character
from app.services.character.availability import call_allowed
from app.services.character import media as media_service
from app.services.character.chat_svc import free_chat_turn_count
from app.services.character.relationship import get_stage
from app.services.common.cursor import decode_cursor
from app.services.conversation import end_call, list_conversations, list_messages, start_call
from app.services.conversation.service import abandon_call, photos_for_messages
from app.services.conversation.timeline import logical_time
from app.services.character_chat.planner import TurnPlanner
from app.services.character_chat.service import (
    get_chat_llm_client,
    get_turn_planner,
    send_message,
)
from app.api.content_access import require_character, require_character_ref
from app.services.content_access import viewer_is_adult

router = APIRouter(prefix="/api/v1", tags=["conversations"])
MAX_BIGINT = 2**63 - 1


def _invalid_cursor() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="cursor가 유효하지 않습니다.",
    )


def _response_logical_time(message) -> datetime:
    value = logical_time(message)
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


@router.get("/conversations", response_model=ConversationListResponse)
async def conversations(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await list_conversations(
        db, member_id, adult=await viewer_is_adult(db, member_id)
    )
    return ConversationListResponse(conversations=[ConversationRow(**r) for r in rows])


@router.get("/conversations/{character_id}/messages", response_model=MessageListResponse)
async def messages(
    character_id: int,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    await require_character(db, character_id=character_id, member_id=member_id)
    cursor_occurred_at = None
    cursor_id = None
    if cursor:
        cursor_payload = decode_cursor(cursor)
        try:
            raw_cursor_id = cursor_payload["id"]
            if (
                isinstance(raw_cursor_id, bool)
                or not isinstance(raw_cursor_id, int)
                or not 1 <= raw_cursor_id <= MAX_BIGINT
            ):
                raise ValueError("invalid cursor id")
            cursor_id = raw_cursor_id
            if "occurred_at" in cursor_payload:
                cursor_occurred_at = datetime.fromisoformat(
                    cursor_payload["occurred_at"]
                )
                if cursor_occurred_at.utcoffset() is None:
                    raise ValueError("timezone-naive cursor")
        except (KeyError, OverflowError, TypeError, ValueError):
            raise _invalid_cursor() from None
    rows, next_cursor = await list_messages(
        db,
        member_id=member_id,
        character_id=character_id,
        limit=limit,
        cursor_occurred_at=cursor_occurred_at,
        cursor_id=cursor_id,
    )
    photos = await photos_for_messages(db, rows, member_id=member_id)
    items = [
        MessageItem(
            id=m.id,
            role=m.sender_type,
            message_type=m.message_type,
            content=m.content,
            call_id=m.video_chatting_id,
            created_at=_response_logical_time(m),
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
    await require_character(db, character_id=character_id, member_id=member_id)
    # 앱만 막으면 우회된다. 준비 안 된 캐릭터는 여기서도 거절한다.
    if not await call_allowed(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="아직 통화를 준비 중인 캐릭터입니다.",
        )
    call = await start_call(db, member_id=member_id, character_id=character_id)
    await db.commit()
    character_uid = await db.scalar(
        select(Character.character_uid).where(Character.id == character_id)
    )
    turn_count = (
        await free_chat_turn_count(member_id, character_uid)
        if character_uid is not None
        else None
    )
    return CallResponse(
        call_id=call.id,
        status=call.status,
        started_at=call.started_at,
        mission_stage=call.mission_stage,
        turn_count=turn_count,
    )


@router.post("/calls/{call_id}/abandon", status_code=status.HTTP_204_NO_CONTENT)
async def abandon(
    call_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """통화 중 뒤로가기. run 종류에 맞게 판정 없이 닫는다.

    챕터 도전은 `ABANDONED`, 관계 완주 뒤 FREE_CHAT은 `COMPLETED`가 된다.
    둘 다 성패 정산은 하지 않으며, 닫지 않으면 다음 진입이 열린 run을 이어받는다.
    """
    await abandon_call(db, member_id=member_id, call_id=call_id)
    await db.commit()


@router.post("/calls/{call_id}/end", response_model=CallResponse)
async def end(
    call_id: int,
    body: EndCallRequest | None = None,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    ended = await end_call(
        db,
        member_id=member_id,
        call_id=call_id,
        mission_cleared=body.mission_cleared if body else None,
    )
    call = ended.call
    stage = await get_stage(db, member_id=member_id, character_id=call.character_id)
    # 판정이 났으면 그 결과를 보여 줄 영상을 함께 준다. 아직 안 만든 단계면 null 이고
    # 앱은 결말 영상 없이 넘어간다 — 영상이 없다고 판정이 막히면 안 된다.
    result_video_url = None
    if call.mission_cleared is not None and call.mission_stage:
        result_video_url = await media_service.stage_result_video_url(
            db, call.character_id, stage=call.mission_stage, cleared=call.mission_cleared
        )
    character_uid = await db.scalar(
        select(Character.character_uid).where(Character.id == call.character_id)
    )
    turn_count = (
        await free_chat_turn_count(member_id, character_uid)
        if character_uid is not None
        else None
    )
    await db.commit()
    return CallResponse(
        call_id=call.id,
        status=call.status,
        started_at=call.started_at,
        ended_at=call.ended_at,
        mission_stage=call.mission_stage,
        mission_cleared=call.mission_cleared,
        stage=stage,
        result_video_url=result_video_url,
        final_dialogue=ended.final_dialogue,
        reason_codes=list(ended.reason_codes),
        turn_count=turn_count,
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
    await require_character_ref(
        db, character_ref=character_ref, member_id=member_id
    )
    result = await send_message(
        db,
        member_id=member_id,
        character_ref=character_ref,
        message=request.message,
        stage=request.stage,
        chat_client=chat_client,
        planner=planner,
        tts_client_id=request.tts_client_id,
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
