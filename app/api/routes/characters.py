from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_member_id
from app.api.schemas.character import CharacterProfileResponse
from app.db.session import get_db
from app.services.character import get_character_profile

router = APIRouter(prefix="/api/v1", tags=["characters"])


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
