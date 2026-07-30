from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_required_member_id
from app.api.schemas.explore import (
    ExploreCharacter,
    ExploreResponse,
    SwipeRequest,
    SwipeResponse,
)
from app.db.session import get_db
from app.services.character.explore import list_explore, record_swipe
from app.services.common.cursor import decode_cursor

router = APIRouter(prefix="/api/v1", tags=["explore"])


@router.get("/explore", response_model=ExploreResponse)
async def explore_feed(
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
):
    """탐색 탭 피드. explore_video를 가진 캐릭터를 프로필 영상·신상·태그와 함께 반환."""
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    cards, next_cursor = await list_explore(db, cursor_id=cursor_id, limit=limit)
    return ExploreResponse(
        characters=[ExploreCharacter(**c) for c in cards], next_cursor=next_cursor
    )


@router.post("/explore/{character_id}/swipe", response_model=SwipeResponse)
async def swipe_character(
    character_id: int,
    body: SwipeRequest,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """탐색 스와이프 기록(defer·reject). 로그인 필요."""
    ok = await record_swipe(
        db, member_id=member_id, character_id=character_id, action=body.action
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다."
        )
    await db.commit()
    return SwipeResponse(character_id=character_id, action=body.action)
