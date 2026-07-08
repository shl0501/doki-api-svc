from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.character_list import CharacterCard, CharacterListResponse
from app.api.schemas.follow import FollowResponse
from app.db.session import get_db
from app.services.character import follow, list_following, unfollow

router = APIRouter(prefix="/api/v1", tags=["follows"])


@router.post("/characters/{character_id}/follow", response_model=FollowResponse)
async def follow_character(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    count = await follow(db, member_id=member_id, character_id=character_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다.")
    await db.commit()
    return FollowResponse(character_id=character_id, following=True, follower_count=count)


@router.delete("/characters/{character_id}/follow", response_model=FollowResponse)
async def unfollow_character(
    character_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    count = await unfollow(db, member_id=member_id, character_id=character_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다.")
    await db.commit()
    return FollowResponse(character_id=character_id, following=False, follower_count=count)


@router.get("/members/me/following", response_model=CharacterListResponse)
async def my_following(
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = await list_following(db, member_id)
    # CharacterCard.from_model은 Task 4에서 승격됨 (introduce→description, total_follower→follower_count, is_online→online)
    cards = [CharacterCard.from_model(c) for c in rows]
    return CharacterListResponse(characters=cards, next_cursor=None)
