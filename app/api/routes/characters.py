from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_member_id_allow_dev, get_optional_member_id
from app.api.schemas.action import CharacterActionItem, CharacterActionListResponse
from app.api.schemas.call_video import CallVideosResponse
from app.api.schemas.character import CharacterProfileResponse
from app.api.schemas.character_list import CharacterCard, CharacterListResponse
from app.api.schemas.clip import CallClipsResponse
from app.db.session import get_db
from app.models.character.character_clip import ClipStage
from app.models.character.character_photo import PhotoAccessTier
from app.services import storage
from app.services.character import action as action_service
from app.services.character import clip as clip_service
from app.services.character import photo as photo_service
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
    stage: int = Query(ClipStage.DEFAULT, ge=ClipStage.MIN, le=ClipStage.MAX),
    db: AsyncSession = Depends(get_db),
):
    """통화 재생용 클립을 재생 역할별로 반환(idle 무드 풀·speaking·reaction·followup·action).

    character_clip 자산 구조를 쓰는 신규 경로다(ADR-0014). live 상태·활성 슬롯만 노출한다.

    stage는 이 사용자가 이 캐릭터와 어디까지 올라갔는지다(ADR-0015). 단계마다 의상·장소가
    통째로 다른 세트를 한 벌씩 두므로 한 통화는 한 단계의 세트만 튼다. 요청한 단계의 세트가
    아직 없으면 아래 단계로 내려가고, 실제로 고른 단계를 응답의 stage로 돌려준다.
    """
    if not await video_service.character_exists(db, character_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="캐릭터를 찾을 수 없습니다."
        )
    data = await clip_service.call_clips(db, character_id, stage=stage)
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
        stage_preview_urls=result.stage_preview_urls,
    )


@router.get("/characters/{character_id}/photos")
async def character_chat_photos(
    character_id: int,
    scenario: str | None = None,
    member_id: int | None = Depends(get_optional_member_id),
    db: AsyncSession = Depends(get_db),
):
    """채팅에서 보낼 수 있는 사진 목록.

    유료 사진 중 아직 해금하지 않은 것은 locked=true 로 내려가고 url 이 비어 있다. URL 을
    주고 나서 클라이언트가 가리는 방식은 네트워크 탭에서 그냥 보이므로 아예 주지 않는다.
    """
    return await photo_service.chat_photos(
        db, character_id, member_id=member_id, scenario=scenario
    )


@router.post("/characters/{character_id}/photos/{photo_id}/unlock")
async def unlock_chat_photo(
    character_id: int,
    photo_id: int,
    member_id: int = Depends(get_member_id_allow_dev),
    db: AsyncSession = Depends(get_db),
):
    """유료 사진 1장을 해금한다. 이미 푼 사진이면 크레딧을 더 쓰지 않고 그대로 돌려준다.

    크레딧 차감은 아직 붙이지 않았다 — 해금 기록(member_photo_unlock)만 남긴다. 결제 연동
    시 이 자리에서 credit 서비스를 부르고 credit_history_id 를 함께 기록하면 된다.
    """
    photo = await photo_service.get_photo(db, photo_id)
    if photo is None or photo.character_id != character_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"사진을 찾을 수 없습니다: {photo_id}"
        )

    already = await photo_service.already_unlocked(db, member_id, photo_id)
    if photo.access_tier == PhotoAccessTier.PAID and not already:
        # TODO: 크레딧 차감. user_credit 잔액 확인 -> 차감 -> credit_history 기록 후
        #       그 id 를 record_unlock 에 넘긴다.
        await photo_service.record_unlock(
            db, member_id=member_id, photo_id=photo_id, spent_credit=photo.unlock_cost
        )
        await db.commit()

    return {
        "photo_id": photo.id,
        "photo_key": photo.photo_key,
        "already_unlocked": already,
        "spent_credit": 0 if already else (photo.unlock_cost or 0),
        "url": await photo_service.photo_url(db, photo),
    }
