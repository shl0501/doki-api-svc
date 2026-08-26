"""내가 좋아요한 것 목록 — MY 탭이 쓴다.

좋아요는 이미 쇼츠·갤러리에 각각 붙어 있지만(POST .../like) "내가 누른 것"을 되짚는
경로가 없었다. 화면은 목업으로 채워져 있었다.

썸네일 URL 을 함께 준다. media_id 만 주면 클라이언트가 그릴 수 없고, 목록은 작은
그림이 여러 개 깔리는 자리라 원본(2~3MB)이 아니라 축소본을 가리켜야 한다.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import get_required_member_id
from app.api.schemas.likes import (
    LikedGalleryMedia,
    LikedGalleryListResponse,
    LikedShortsItem,
    LikedShortsListResponse,
)
from app.db.session import get_db
from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_like import GalleryLike
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.shorts.shorts import Shorts
from app.models.shorts.shorts_like import ShortsLike
from app.services.storage import s3 as storage

router = APIRouter(prefix="/api/v1/members/me/likes", tags=["likes"])

# 목록은 작은 그림이 여러 개 깔리는 자리다. 원본 대신 축소본을 쓴다.
PREVIEW_VARIANTS = ("thumb", "original")


async def _preview_urls(db: AsyncSession, media_ids: list[int]) -> dict[int, str]:
    """media_id -> 미리보기 URL. 썸네일이 있으면 그것, 없으면 원본."""
    if not media_ids:
        return {}
    rows = await db.execute(
        select(FileStore.media_id, FileStore.key, FileStore.variant_type)
        .where(
            FileStore.media_id.in_(set(media_ids)),
            FileStore.variant_type.in_(PREVIEW_VARIANTS),
        )
        # thumb 이 먼저 오게 해서 setdefault 가 축소본을 집게 한다.
        .order_by(FileStore.media_id, (FileStore.variant_type != "thumb"))
    )
    out: dict[int, str] = {}
    for media_id, key, _variant in rows.all():
        out.setdefault(media_id, storage.public_url(key))
    return out


@router.get("/shorts", response_model=LikedShortsListResponse)
async def liked_shorts(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    rows = list(
        await db.scalars(
            select(Shorts)
            .join(ShortsLike, ShortsLike.shorts_id == Shorts.id)
            .options(selectinload(Shorts.character))
            .where(ShortsLike.member_id == member_id)
            .order_by(ShortsLike.id.desc())
            .limit(limit)
        )
    )
    previews = await _preview_urls(db, [s.media_id for s in rows])
    return LikedShortsListResponse(
        items=[
            LikedShortsItem(
                id=s.id,
                character_id=s.character_id,
                character_name=s.character.name if s.character else None,
                caption=s.caption,
                thumb_url=previews.get(s.media_id),
            )
            for s in rows
        ]
    )


@router.get("/gallery", response_model=LikedGalleryListResponse)
async def liked_gallery(
    limit: Annotated[int, Query(ge=1, le=200)] = 60,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """좋아요한 게시글에 담긴 미디어를 한 장씩 편다.

    게시글 단위로 주면 화면이 캡션·묶음을 다시 풀어야 한다. MY 탭은 사진·영상만
    훑는 자리라 여기서 펴서 내려보낸다.
    """
    rows = (
        await db.execute(
            select(
                Gallery.id,
                Gallery.character_id,
                GalleryMedia.media_id,
                Media.media_type,
                FileStore.key,
                FileStore.variant_type,
                GalleryMedia.content_order,
            )
            .join(GalleryLike, GalleryLike.gallery_id == Gallery.id)
            .join(GalleryMedia, GalleryMedia.gallery_id == Gallery.id)
            .join(Media, Media.id == GalleryMedia.media_id)
            .join(FileStore, FileStore.media_id == Media.id)
            .where(
                GalleryLike.member_id == member_id,
                FileStore.variant_type.in_(("thumb", "large", "original")),
            )
            .order_by(GalleryLike.id.desc(), GalleryMedia.content_order, GalleryMedia.id)
        )
    ).all()

    # 미디어 하나에 변형이 여러 개 온다. 목록용(thumb)과 크게 볼 것(large > original)을 나눠 담는다.
    order: list[tuple[int, int, int]] = []       # (gallery_id, character_id, media_id)
    thumbs: dict[int, str] = {}
    fulls: dict[int, tuple[int, str]] = {}       # media_id -> (우선순위, url)
    kinds: dict[int, bool] = {}
    rank = {"large": 0, "original": 1}

    for gallery_id, character_id, media_id, media_type, key, variant, _order in rows:
        if media_id not in kinds:
            kinds[media_id] = (media_type == "video")
            order.append((gallery_id, character_id, media_id))
        url = storage.public_url(key)
        if variant == "thumb":
            thumbs.setdefault(media_id, url)
        else:
            current = fulls.get(media_id)
            score = rank.get(variant, 9)
            if current is None or score < current[0]:
                fulls[media_id] = (score, url)

    items = []
    for gallery_id, character_id, media_id in order[:limit]:
        is_video = kinds.get(media_id, False)
        full = fulls.get(media_id, (9, None))[1]
        items.append(
            LikedGalleryMedia(
                gallery_id=gallery_id,
                character_id=character_id,
                is_video=is_video,
                # 영상은 목록에서도 정지컷(thumb)을 쓴다.
                thumb_url=thumbs.get(media_id) or full,
                url=full or thumbs.get(media_id),
            )
        )
    return LikedGalleryListResponse(items=items)
