from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_member_id, get_required_member_id
from app.api.schemas.gallery import GalleryItem, GalleryListResponse, LikeResponse
from app.db.session import get_db
from app.models.media.access_tier import ContentAccessTier
from app.services.common.cursor import decode_cursor
from app.services.gallery import (
    get_galleries,
    like_gallery,
    liked_gallery_ids,
    media_entries_for_galleries,
    media_thumb_urls_for_galleries,
    unlike_gallery,
)
from app.services.gallery.service import media_ids_in_order
from app.services.content_access import (
    ContentAccessDenied,
    require_audience_access,
    viewer_sees_adult,
)
from app.api.content_access import access_denied, require_character
from app.models.gallery.gallery import Gallery

router = APIRouter(prefix="/api/v1", tags=["gallery"])


@router.get("/characters/{character_id}/gallery", response_model=GalleryListResponse)
async def list_gallery(
    character_id: int,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    await require_character(db, character_id=character_id, member_id=member_id)
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    rows, like_counts, next_cursor = await get_galleries(
        db,
        character_id=character_id,
        cursor_id=cursor_id,
        limit=limit,
        adult=await viewer_sees_adult(db, member_id),
    )
    liked = await liked_gallery_ids(db, member_id, [g.id for g in rows]) if member_id else set()
    entry_map = await media_entries_for_galleries(db, [g.id for g in rows])
    thumb_map = await media_thumb_urls_for_galleries(db, [g.id for g in rows])
    items = [
        GalleryItem(
            id=g.id,
            caption=g.caption,
            media_ids=media_ids_in_order(g),
            media_urls=[u for u, _ in entry_map.get(g.id, [])],
            media_types=[t for _, t in entry_map.get(g.id, [])],
            thumb_urls=thumb_map.get(g.id, []),
            like_count=like_counts.get(g.id, 0),
            liked=g.id in liked,
            is_paid=g.access_tier == ContentAccessTier.PAID,
            unlock_cost=g.unlock_cost,
            created_at=g.created_at,
        )
        for g in rows
    ]
    return GalleryListResponse(items=items, next_cursor=next_cursor)


@router.post("/gallery/{gallery_id}/like", response_model=LikeResponse)
async def like(
    gallery_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    gallery = await db.get(Gallery, gallery_id)
    if gallery is not None:
        await require_character(
            db, character_id=gallery.character_id, member_id=member_id
        )
        try:
            await require_audience_access(
                db, audience_rating=gallery.audience_rating, member_id=member_id
            )
        except ContentAccessDenied as exc:
            raise access_denied(exc) from exc
    count = await like_gallery(db, member_id=member_id, gallery_id=gallery_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="갤러리를 찾을 수 없습니다.")
    await db.commit()
    return LikeResponse(liked=True, like_count=count)


@router.delete("/gallery/{gallery_id}/like", response_model=LikeResponse)
async def unlike(
    gallery_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    gallery = await db.get(Gallery, gallery_id)
    if gallery is not None:
        await require_character(
            db, character_id=gallery.character_id, member_id=member_id
        )
        try:
            await require_audience_access(
                db, audience_rating=gallery.audience_rating, member_id=member_id
            )
        except ContentAccessDenied as exc:
            raise access_denied(exc) from exc
    count = await unlike_gallery(db, member_id=member_id, gallery_id=gallery_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="갤러리를 찾을 수 없습니다.")
    await db.commit()
    return LikeResponse(liked=False, like_count=count)
