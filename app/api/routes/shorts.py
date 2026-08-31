from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_member_id, get_required_member_id
from app.api.schemas.shorts import LikeResponse, ShortsItem, ShortsListResponse
from app.db.session import get_db
from app.services import moderation
from app.services.member import guest_limits
from app.services.character.profile_photo import profile_photo_urls
from app.services.common.cursor import decode_cursor
from app.services.shorts import (
    get_shorts,
    like_shorts,
    liked_shorts_ids,
    shorts_dimensions,
    shorts_media_types,
    shorts_thumbnail_urls,
    shorts_variant_urls,
    shorts_video_urls,
    unlike_shorts,
)

router = APIRouter(prefix="/api/v1", tags=["shorts"])


@router.get("/shorts", response_model=ShortsListResponse)
async def list_shorts(
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    character_id: int | None = None,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    blocked = await moderation.blocked_character_ids(db, member_id)
    # 게스트는 맛만 본다. 목록을 줄여서 돌려주면 앱이 그 끝에서 가입을 청한다 —
    # 다음 장을 막는 것만으로는 부족하다. 첫 장이 20편이면 스무 편을 다 보게 된다.
    guest = await guest_limits.is_guest(db, member_id)
    if guest:
        limit = min(limit, guest_limits.GUEST_SHORTS_LIMIT)
    rows, next_cursor = await get_shorts(
        db,
        cursor_id=cursor_id,
        limit=limit,
        excluded_character_ids=blocked,
        character_id=character_id,
    )
    if guest:
        # 더 있어도 알리지 않는다. 커서를 주면 앱이 계속 넘긴다.
        next_cursor = None
    liked = await liked_shorts_ids(db, member_id, [s.id for s in rows]) if member_id else set()
    media_ids = [s.media_id for s in rows]
    urls = await shorts_video_urls(db, media_ids)
    thumbs = await shorts_thumbnail_urls(db, media_ids)
    variants = await shorts_variant_urls(db, media_ids)
    kinds = await shorts_media_types(db, media_ids)
    sizes = await shorts_dimensions(db, media_ids)
    photos = await profile_photo_urls(db, [s.character_id for s in rows])
    items = [
        ShortsItem(
            id=s.id,
            character_id=s.character_id,
            character_name=s.character.name if s.character else None,
            handle=s.character.handle if s.character else None,
            profile_photo_url=photos.get(s.character_id),
            caption=s.caption,
            sound=s.sound,
            media_id=s.media_id,
            media_type=kinds.get(s.media_id, "video"),
            video_url=urls.get(s.media_id),
            thumbnail_url=thumbs.get(s.media_id),
            variants=variants.get(s.media_id, {}),
            width=(sizes.get(s.media_id) or (None, None))[0],
            height=(sizes.get(s.media_id) or (None, None))[1],
            like_count=s.like_count,
            comment_count=s.comment_count,
            liked=s.id in liked,
            created_at=s.created_at,
        )
        for s in rows
    ]
    return ShortsListResponse(shorts=items, next_cursor=next_cursor, guest_limited=guest)


@router.post("/shorts/{shorts_id}/like", response_model=LikeResponse)
async def like(
    shorts_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    count = await like_shorts(db, member_id=member_id, shorts_id=shorts_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="쇼츠를 찾을 수 없습니다.")
    await db.commit()
    return LikeResponse(liked=True, like_count=count)


@router.delete("/shorts/{shorts_id}/like", response_model=LikeResponse)
async def unlike(
    shorts_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    count = await unlike_shorts(db, member_id=member_id, shorts_id=shorts_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="쇼츠를 찾을 수 없습니다.")
    await db.commit()
    return LikeResponse(liked=False, like_count=count)
