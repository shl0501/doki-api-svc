from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_member_id
from app.api.schemas.action import CharacterActionItem, CharacterActionListResponse
from app.api.schemas.call_video import CallVideosResponse
from app.api.schemas.character import CharacterProfileResponse
from app.api.schemas.character_list import CharacterCard, CharacterListResponse
from app.api.schemas.clip import CallClipsResponse
from app.db.session import get_db
from app.services import storage
from app.services.character import action as action_service
from app.services.character import clip as clip_service
from app.services.character import get_character_profile, list_characters
from app.services.character import video as video_service
from app.services.common.cursor import decode_cursor

router = APIRouter(prefix="/api/v1", tags=["characters"])


@router.get("/characters/search", response_model=CharacterListResponse)
async def search_characters(
    q: Annotated[str, Query(min_length=1, max_length=100)],
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
):
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    rows, next_cursor = await list_characters(db, query=q, cursor_id=cursor_id, limit=limit)
    return CharacterListResponse(
        characters=[CharacterCard.from_model(c) for c in rows], next_cursor=next_cursor
    )


@router.get("/characters", response_model=CharacterListResponse)
async def list_all_characters(
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
):
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    rows, next_cursor = await list_characters(db, cursor_id=cursor_id, limit=limit)
    return CharacterListResponse(
        characters=[CharacterCard.from_model(c) for c in rows], next_cursor=next_cursor
    )


@router.get("/characters/{character_id}/call-videos", response_model=CallVideosResponse)
async def character_call_videos(
    character_id: int,
    db: AsyncSession = Depends(get_db),
):
    """통화 재생용 영상을 play_type별(idle 무드 풀·speaking·reaction)로 반환."""
    if not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다."
        )
    data = await video_service.call_videos(db, character_id)
    return CallVideosResponse(**data)


@router.get("/characters/{character_id}/call-clips", response_model=CallClipsResponse)
async def character_call_clips(
    character_id: int,
    db: AsyncSession = Depends(get_db),
):
    """통화 재생용 클립을 재생 역할별로 반환(idle 무드 풀·speaking·reaction·followup·action).

    character_clip 자산 구조를 쓰는 신규 경로다(ADR-0014). live 상태·활성 슬롯만 노출한다.
    """
    if not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다."
        )
    data = await clip_service.call_clips(db, character_id)
    return CallClipsResponse(**data)


@router.get("/characters/{character_id}/actions", response_model=CharacterActionListResponse)
async def character_actions(
    character_id: int,
    db: AsyncSession = Depends(get_db),
):
    """캐릭터 고유 행동(유저 클릭 발동). 활성 행동만 순서대로 반환(ADR-0013)."""
    if not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다."
        )
    rows = await action_service.list_actions(db, character_id, active_only=True)
    items = [
        CharacterActionItem(
            id=a.id,
            label=a.label,
            icon=a.icon,
            description=a.description,
            sort_order=a.sort_order,
            is_active=a.is_active,
            url=storage.public_url(key),
            asset_id=storage.asset_id_from_key(key),
        )
        for a, key in rows
    ]
    return CharacterActionListResponse(
        character_id=character_id, actions=items, count=len(items)
    )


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
        gender=result.character.gender,
        age=result.character.age,
        description=result.character.description,
        job=result.character.job,
        height=result.character.height,
        hobby=result.character.hobby,
        likes=result.character.likes,
        tmi=result.character.tmi,
        gallery_count=result.gallery_count,
        is_following=result.is_following,
        profile_photo_url=result.profile_photo_url,
        profile_video_url=result.profile_video_url,
    )
