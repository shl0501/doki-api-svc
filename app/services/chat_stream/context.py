from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services.character_chat.service import _get_or_create_room
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.content_access import ContentAccessDenied, require_character_ref_access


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
    db: AsyncSession, *, character_ref: str, member_id: int
) -> Character:
    try:
        character = await require_character_ref_access(
            db, character_ref=character_ref, member_id=member_id
        )
    except ContentAccessDenied as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    if character is None or not character.handle:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="캐릭터를 찾을 수 없습니다.",
        )
    # 채팅을 내보낼지는 값이다 — 우리가 가진 챕터 사본의 모양이 아니다(ADR-0017).
    if not character.chat_enabled:
        raise ChatStreamNotAvailable(character.id)
    return character


async def resolve_owned_turn(
    db: AsyncSession, *, member_id: int, character_ref: str, turn_id: str
) -> tuple[Character, ChatStreamTurn]:
    """이 회원·이 캐릭터의 턴인지 확인하고 캐릭터 행과 턴 행을 함께 돌려준다.

    없는 턴과 남의 턴을 같은 404 로 답한다 — 구분해 주면 턴 id 로 존재 여부를 캐물을 수 있다.
    run 이 아직 안 붙은 턴도 같은 404 다(관측할 원본이 없다).
    """
    character = await resolve_stream_character(
        db, character_ref=character_ref, member_id=member_id
    )
    turn = await ChatStreamLedger.owned(
        db, turn_id=turn_id, member_id=member_id, character_id=character.id
    )
    if turn is None or not turn.chat_svc_run_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="턴을 찾을 수 없습니다.",
        )
    return character, turn


async def resolve_stream_context(
    db: AsyncSession, *, member_id: int, character_ref: str
) -> StreamContext:
    character = await resolve_stream_character(
        db, character_ref=character_ref, member_id=member_id
    )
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
