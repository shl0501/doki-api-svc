from dataclasses import dataclass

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
    character_handle: str
    chat_character_id: str
    chatting_room_id: int


async def get_or_create_stream_room(
    db: AsyncSession, *, member_id: int, character_id: int
):
    return await _get_or_create_room(
        db, member_id=member_id, character_id=character_id
    )


async def resolve_stream_context(
    db: AsyncSession, *, member_id: int, character_ref: str
) -> StreamContext:
    if character_ref.isdigit():
        character = await db.get(Character, int(character_ref))
    else:
        character = await db.scalar(
            select(Character).where(Character.handle == character_ref)
        )
    if character is None or not character.handle:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="캐릭터를 찾을 수 없습니다.",
        )
    if character.chat_character_id is None:
        raise ChatStreamNotAvailable(character.id)
    room = await get_or_create_stream_room(
        db, member_id=member_id, character_id=character.id
    )
    await db.flush()
    return StreamContext(
        character_id=character.id,
        character_handle=character.handle,
        chat_character_id=character.chat_character_id,
        chatting_room_id=room.id,
    )
