from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.services.character_chat.service import _get_or_create_room


class ChatStreamNotAvailable(HTTPException):
    def __init__(self, character_id: int):  # noqa: ARG002
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "CHAT_STREAM_NOT_AVAILABLE"},
        )


@dataclass(frozen=True, slots=True)
class StreamContext:
    character_id: int
    character_uid: UUID
    character_handle: str
    chatting_room_id: int
    video_chatting_id: int | None = None


async def get_or_create_stream_room(
    db: AsyncSession, *, member_id: int, character_id: int
):
    return await _get_or_create_room(
        db, member_id=member_id, character_id=character_id
    )


async def resolve_stream_character(
    db: AsyncSession, *, character_ref: str
) -> Character:
    identity = (
        Character.id == int(character_ref)
        if character_ref.isdigit()
        else Character.handle == character_ref
    )
    character = await db.scalar(select(Character).where(identity))
    if character is None or not character.handle:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="캐릭터를 찾을 수 없습니다.",
        )
    # 채팅을 내보낼지는 값이다 — 우리가 가진 챕터 사본의 모양이 아니다(ADR-0017).
    if not character.chat_enabled:
        raise ChatStreamNotAvailable(character.id)
    return character


async def resolve_stream_context(
    db: AsyncSession, *, member_id: int, character_ref: str
) -> StreamContext:
    character = await resolve_stream_character(db, character_ref=character_ref)
    from app.services.conversation.finalization import lock_pair
    await lock_pair(db, member_id, character.id)
    room = await get_or_create_stream_room(
        db, member_id=member_id, character_id=character.id
    )
    await db.flush()
    from app.services.conversation.finalization import capture_admitted_call
    call_id = await capture_admitted_call(db, member_id=member_id, character_id=character.id)
    return StreamContext(
        character_id=character.id,
        character_uid=character.character_uid,
        character_handle=character.handle,
        chatting_room_id=room.id,
        video_chatting_id=call_id,
    )
