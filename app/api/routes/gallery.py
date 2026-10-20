from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_member_id, get_required_member_id
from app.api.content_locale import resolve_content_locale
from app.api.schemas.gallery import GalleryItem, GalleryListResponse, LikeResponse
from app.db.session import get_db
from app.models.media.access_tier import ContentAccessTier
from app.models.member.content_locale import ContentLocale
from app.services.client_platform import client_is_web
from app.services.pricing import viewer_pays_nothing
from app.services.common.cursor import decode_cursor
from app.services.content_localization import localized_caption
from app.services.gallery import (
    exclusive_shorts_for_galleries,
    get_galleries,
    like_gallery,
    liked_gallery_ids,
    media_entries_for_galleries,
    media_thumb_urls_for_galleries,
    unlike_gallery,
)
from app.services.gallery.service import media_ids_in_order
from app.services.media.blur import blurred_thumb_urls
from app.services.character.relationship import GIRLFRIEND_STAGE, get_stage
from app.services.credit.commerce import member_shorts_entitlements, primary_shorts_offers
from app.services.content_access import (
    ContentAccessDenied,
    AUDIENCE_ADULT,
    AUDIENCE_ALL,
    app_hidden_media_ids,
    require_audience_access,
    adult_lock_reason,
    viewer_lists_adult_items,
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
    locale: ContentLocale | None = Query(default=None, description="Authored content locale; defaults to the account language"),
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    character = await require_character(
        db, character_id=character_id, member_id=member_id
    )
    cursor_id = decode_cursor(cursor)["id"] if cursor else None
    rows, like_counts, next_cursor = await get_galleries(
        db,
        character_id=character_id,
        cursor_id=cursor_id,
        limit=limit,
        adult=await viewer_lists_adult_items(db),
    )
    content_locale = await resolve_content_locale(db, locale, member_id)
    # 앱에서 숨긴 파일이 하나라도 든 글은 앱 응답에서 뺀다(웹은 그대로). 다음 장 커서는
    # 거르기 전 줄로 이미 정해져 있어 건너뛰는 글은 없다.
    hidden = await app_hidden_media_ids(db, [m for g in rows for m in media_ids_in_order(g)])
    if hidden:
        rows = [g for g in rows if not hidden.intersection(media_ids_in_order(g))]
    liked = await liked_gallery_ids(db, member_id, [g.id for g in rows]) if member_id else set()
    entry_map = await media_entries_for_galleries(db, [g.id for g in rows])
    thumb_map = await media_thumb_urls_for_galleries(db, [g.id for g in rows])
    blurred = await blurred_thumb_urls(
        db, [m for g in rows for m in media_ids_in_order(g)]
    )

    # "너에게만" — 같은 미디어의 숏츠가 유료인 글. 두 문을 다 지나야 열린다:
    # 여자친구 단계(탭이 열린다) + 크레딧 구매(그 글이 열린다). 구매 기록은 숏츠 것을 쓴다.
    # 웹은 구매 문 하나뿐이다(아래).
    exclusive = await exclusive_shorts_for_galleries(db, [g.id for g in rows])
    exclusive_shorts_ids = [s.id for s in exclusive.values()]
    entitled = await member_shorts_entitlements(
        db, member_id=member_id, shorts_ids=exclusive_shorts_ids
    )
    offers = await primary_shorts_offers(db, exclusive_shorts_ids)
    # 해외 접속자 무료면 `entitled` 가 이미 전부다(여자친구 단계는 그대로 본다). 가격은 0.
    free = await viewer_pays_nothing(db)
    # 웹은 여자친구 단계를 묻지 않는다 — 구매(권한) 하나로 연다. 웹은 통화로만 관계를 쌓고
    # 글 채팅이 없어서, 단계 문을 두면 "너에게만"을 살 길이 사실상 막힌다. 앱은 두 문 그대로다.
    if client_is_web():
        is_girlfriend = True
    else:
        is_girlfriend = bool(exclusive) and (
            await get_stage(db, member_id=member_id, character_id=character_id)
        ) >= GIRLFRIEND_STAGE

    # 성인 등급. 웹은 인증 전에도 성인 글을 목록에 넣어 준다(흐림 + 인증 안내를 그리라고).
    # 그러려면 **등급을 알려 줘야** 하고 원본은 주지 말아야 한다 — 예전에는 등급을 안 실어
    # 보내서 웹이 흐리지 못했고, 원본 주소까지 나가 인증 전의 방문자가 그대로 볼 수 있었다.
    sees_adult = await viewer_sees_adult(db, member_id)
    lock_reason = None if sees_adult else await adult_lock_reason(db, member_id)

    items = []
    for g in rows:
        twin = exclusive.get(g.id)
        offer = offers.get(twin.id) if twin is not None else None
        rating = (
            AUDIENCE_ADULT
            if AUDIENCE_ADULT in (g.audience_rating, character.audience_rating)
            else AUDIENCE_ALL
        )
        adult_locked = rating == AUDIENCE_ADULT and not sees_adult
        locked = twin is not None and not (is_girlfriend and twin.id in entitled)
        items.append(
            GalleryItem(
                id=g.id,
                caption=localized_caption(g.caption, content_locale),
                media_ids=media_ids_in_order(g),
                media_urls=(
                    []
                    if locked or adult_locked
                    else [u for u, _ in entry_map.get(g.id, [])]
                ),
                media_types=[t for _, t in entry_map.get(g.id, [])],
                # 못 여는 글(성인 인증 전·여자친구 전·아직 안 산 글)은 **흐린 사본**만 준다 —
                # 무엇이 있는지는 보이되 원본 썸네일(사진 글은 원본 그림 자체)이 새지 않게.
                # 흐린 사본이 없는 장은 뺀다(원본으로 떨어지지 않는다).
                #
                # 예전에는 여자친구 전이면 흐린 사본도 안 줘서 "너에게만" 탭이 "여자친구가 되면
                # 열려요" 문구만 남았다 — 무엇이 기다리는지 모르니 관계를 올릴 이유가 약했다.
                # 같은 미디어의 흐린 사본은 숏츠 목록이 이미 누구에게나 주고 있다(쌍둥이 글).
                thumb_urls=(
                    [blurred[m] for m in media_ids_in_order(g) if m in blurred]
                    if locked or adult_locked
                    else thumb_map.get(g.id, [])
                ),
                like_count=like_counts.get(g.id, 0),
                liked=g.id in liked,
                is_paid=twin is not None or g.access_tier == ContentAccessTier.PAID,
                unlock_cost=(
                    0
                    if free and (twin is not None or g.access_tier == ContentAccessTier.PAID)
                    else (
                        (offer.credit_price if offer is not None else twin.unlock_cost)
                        if twin is not None
                        else g.unlock_cost
                    )
                ),
                created_at=g.created_at,
                audience_rating=rating,
                visibility="girlfriend" if twin is not None else "public",
                locked=locked,
                shorts_id=twin.id if twin is not None else None,
                product_id=offer.id if offer is not None else None,
                price_version=offer.price_version if offer is not None else None,
                lock_reason=lock_reason if adult_locked else None,
            )
        )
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
