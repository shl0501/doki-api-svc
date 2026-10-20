"""내가 좋아요한 것 조회 — MY 탭 목록용.

썸네일 URL 을 함께 만든다. media_id 만 주면 클라이언트가 그릴 수 없고, 목록은 작은
그림이 여러 개 깔리는 자리라 원본(2~3MB)이 아니라 축소본을 가리켜야 한다.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_like import GalleryLike
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.shorts.shorts import Shorts
from app.models.shorts.shorts_like import ShortsLike
from app.models.character.character import Character
from app.models.media.access_tier import ContentAccessTier
from app.services.content_access import audience_filter, item_audience_filter
from app.services.character.relationship import GIRLFRIEND_STAGE, get_stage
from app.services.character.profile_fields import localized_profile_fields
from app.services.credit.commerce import member_shorts_entitlements
from app.services.pricing import viewer_pays_nothing
from app.services.gallery.service import exclusive_shorts_for_galleries
from app.services.media.blur import blurred_thumb_urls
from app.services.storage import s3 as storage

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
        out.setdefault(media_id, storage.media_url(key))
    return out


async def liked_shorts(
    db: AsyncSession, *, member_id: int, limit: int, adult: bool = False, locale: str = "ko"
) -> list[dict]:
    """좋아요한 쇼츠 — 좋아요 최신순. 응답 필드 그대로의 dict 를 돌려준다."""
    rows = list(
        await db.scalars(
            select(Shorts)
            .join(ShortsLike, ShortsLike.shorts_id == Shorts.id)
            .join(Character, Character.id == Shorts.character_id)
            .options(selectinload(Shorts.character))
            .where(
                ShortsLike.member_id == member_id,
                Shorts.is_active.is_(True),
                audience_filter(adult=adult),
                item_audience_filter(Shorts.audience_rating, adult=adult),
            )
            .order_by(ShortsLike.id.desc())
            .limit(limit)
        )
    )
    previews = await _preview_urls(db, [s.media_id for s in rows])
    profile_fields = await localized_profile_fields(db, [s.character_id for s in rows], locale)
    # 좋아요는 잠긴 편에도 누를 수 있다. 아직 안 산 유료 편은 흐린 사본만 보여 준다 —
    # 원본 미리보기를 주면 MY 탭이 구매를 건너뛰는 문이 된다.
    paid = [s for s in rows if s.access_tier == ContentAccessTier.PAID]
    entitled = await member_shorts_entitlements(
        db, member_id=member_id, shorts_ids=[s.id for s in paid]
    )
    locked = {s.id for s in paid if s.id not in entitled}
    blurred = await blurred_thumb_urls(db, [s.media_id for s in rows if s.id in locked])
    return [
        {
            "id": s.id,
            "character_id": s.character_id,
            "character_name": profile_fields.get(s.character_id, {}).get("name") or (s.character.name if s.character else None),
            "caption": s.caption,
            "thumb_url": (
                blurred.get(s.media_id) if s.id in locked else previews.get(s.media_id)
            ),
        }
        for s in rows
    ]


async def liked_gallery_media(
    db: AsyncSession, *, member_id: int, limit: int, adult: bool = False
) -> list[dict]:
    """좋아요한 게시글에 담긴 미디어를 한 장씩 편다 — 좋아요 최신순.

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
            .join(Character, Character.id == Gallery.character_id)
            .join(GalleryMedia, GalleryMedia.gallery_id == Gallery.id)
            .join(Media, Media.id == GalleryMedia.media_id)
            .join(FileStore, FileStore.media_id == Media.id)
            .where(
                Gallery.is_active.is_(True),
                GalleryLike.member_id == member_id,
                audience_filter(adult=adult),
                item_audience_filter(Gallery.audience_rating, adult=adult),
                FileStore.variant_type.in_(("thumb", "large", "original")),
            )
            .order_by(GalleryLike.id.desc(), GalleryMedia.content_order, GalleryMedia.id)
        )
    ).all()

    # 미디어 하나에 변형이 여러 개 온다. 목록용(thumb)과 크게 볼 것(large > original)을 나눠 담는다.
    # 행이 (미디어 × 변형)으로 펴져 있어 SQL LIMIT 은 미디어 단위로 정확하지 않다 —
    # 파이썬에서 distinct 미디어 기준으로 자른다. 좋아요 전량을 읽는 셈이라
    # 데이터가 커지면 gallery id 를 서브쿼리로 선제한하는 최적화 여지가 있다.
    order: list[tuple[int, int, int]] = []       # (gallery_id, character_id, media_id)
    thumbs: dict[int, str] = {}
    fulls: dict[int, tuple[int, str]] = {}       # media_id -> (우선순위, url)
    kinds: dict[int, bool] = {}
    rank = {"large": 0, "original": 1}

    for gallery_id, character_id, media_id, media_type, key, variant, _order in rows:
        if media_id not in kinds:
            kinds[media_id] = (media_type == "video")
            order.append((gallery_id, character_id, media_id))
        url = storage.media_url(key)
        if variant == "thumb":
            thumbs.setdefault(media_id, url)
        else:
            current = fulls.get(media_id)
            score = rank.get(variant, 9)
            if current is None or score < current[0]:
                fulls[media_id] = (score, url)

    # "너에게만" 글(짝 숏츠가 유료)은 산 사람에게만 원본을 준다. 안 산 글은 흐린 사본만,
    # 크게 볼 주소는 비운다(목록 `/gallery` 와 같은 문).
    picked = order[:limit]
    exclusive = await exclusive_shorts_for_galleries(db, list({g for g, _, _ in picked}))
    entitled = await member_shorts_entitlements(
        db, member_id=member_id, shorts_ids=[s.id for s in exclusive.values()]
    )
    locked = {g for g, twin in exclusive.items() if twin.id not in entitled}
    if exclusive and await viewer_pays_nothing(db):
        # 해외 접속자 무료는 크레딧만 대신한다 — `entitled` 가 전부여도 여자친구 단계는
        # 그대로 본다(`/gallery` 와 같은 문). 안 그러면 MY 탭이 관계 조건을 건너뛰는 문이 된다.
        # 웹은 이 판정이 언제나 거짓이라(`services.pricing`) 여기 오지 않는다 — 웹 `/gallery` 도
        # 단계를 묻지 않고 구매 하나로 연다.
        owner = {g: c for g, c, _ in picked}
        girlfriend: dict[int, bool] = {}
        for gallery_id in exclusive:
            character_id = owner[gallery_id]
            if character_id not in girlfriend:
                girlfriend[character_id] = (
                    await get_stage(db, member_id=member_id, character_id=character_id)
                ) >= GIRLFRIEND_STAGE
            if not girlfriend[character_id]:
                locked.add(gallery_id)
    blurred = await blurred_thumb_urls(db, [m for g, _, m in picked if g in locked])

    items = []
    for gallery_id, character_id, media_id in picked:
        if gallery_id in locked:
            items.append(
                {
                    "gallery_id": gallery_id,
                    "character_id": character_id,
                    "is_video": kinds.get(media_id, False),
                    "thumb_url": blurred.get(media_id),
                    "url": None,
                }
            )
            continue
        is_video = kinds.get(media_id, False)
        full = fulls.get(media_id, (9, None))[1]
        items.append(
            {
                "gallery_id": gallery_id,
                "character_id": character_id,
                "is_video": is_video,
                # 영상은 목록에서도 정지컷(thumb)을 쓴다.
                "thumb_url": thumbs.get(media_id) or full,
                "url": full or thumbs.get(media_id),
            }
        )
    return items
