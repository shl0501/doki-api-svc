from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_member_id
from app.api.schemas.character import CharacterProfileResponse
from app.api.schemas.character_list import CharacterCard, CharacterListResponse
from app.db.session import get_db
from app.services.character import get_character_profile, list_characters
from app.services.common.cursor import decode_cursor

router = APIRouter(prefix="/api/v1", tags=["characters"])


def _to_cards(rows) -> list[CharacterCard]:
    return [
        CharacterCard(
            id=c.id,
            name=c.name,
            handle=c.handle,
            description=c.introduce,
            follower_count=c.total_follower,
            online=bool(c.is_online),
        )
        for c in rows
    ]


@router.get("/characters/search", response_model=CharacterListResponse)
async def search_characters(
    q: Annotated[str, Query(min_length=1, max_length=100)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
):
    rows, next_cursor = await list_characters(db, query=q, limit=limit)
    return CharacterListResponse(characters=_to_cards(rows), next_cursor=next_cursor)


@router.get("/characters", response_model=CharacterListResponse)
async def list_all_characters(
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
):
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    rows, next_cursor = await list_characters(db, cursor_id=cursor_id, limit=limit)
    return CharacterListResponse(characters=_to_cards(rows), next_cursor=next_cursor)


@router.get("/characters/{character_id}", response_model=CharacterProfileResponse)
async def get_character(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    result = await get_character_profile(db, character_id, member_id)
    if result is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="캐릭터를 찾을 수 없습니다.",
        )
    return CharacterProfileResponse(
        id=result.character.id,
        name=result.character.name,
        handle=result.character.handle,
        introduce=result.character.introduce,
        total_follower=result.character.total_follower,
        gallery_count=result.gallery_count,
        is_following=result.is_following,
    )
