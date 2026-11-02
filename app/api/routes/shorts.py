from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_optional_member_id, get_required_member_id
from app.api.content_locale import resolve_content_locale
from app.models.member.content_locale import ContentLocale
from app.services.character.profile_fields import localized_profile_fields
from app.services.content_localization import localized_caption
from app.api.schemas.shorts import LikeResponse, ShortsItem, ShortsListResponse
from app.db.session import get_db
from app.models.media.access_tier import ContentAccessTier
from app.services import moderation
from app.services.pricing import viewer_pays_nothing
from app.services.media.blur import blurred_thumb_urls
from app.services.member import guest_limits
from app.services.character.profile_photo import profile_photo_urls
from app.services.client_platform import client_is_web
from app.services.common.cursor import decode_cursor
from app.services import app_settings
from app.services.shorts.feed_rank import is_rank_cursor, ranked_shorts, record_view
from app.services.shorts.interleave import mix_seed
from app.services.shorts import (
    get_shorts,
    get_web_mixed_shorts,
    like_shorts,
    liked_shorts_ids,
    shorts_dimensions,
    shorts_media_types,
    shorts_thumbnail_urls,
    shorts_variant_urls,
    shorts_video_urls,
    unlike_shorts,
)
from app.services.credit.commerce import member_shorts_entitlements, primary_shorts_offers
from app.services.content_access import (
    ContentAccessDenied,
    require_audience_access,
    app_hidden_media_ids,
    AUDIENCE_ADULT,
    AUDIENCE_ALL,
    adult_lock_reason,
    viewer_lists_adult_items,
    viewer_sees_adult,
)
from app.api.content_access import access_denied, require_character
from app.models.shorts.shorts import Shorts

router = APIRouter(prefix="/api/v1", tags=["shorts"])


async def _unseen_first(db: AsyncSession) -> bool:
    """피드 순서 스위치. 행이 없거나 값이 틀리면 꺼진 것으로 본다 — 스위치 하나 때문에 쇼츠 목록이 막히면 안 된다."""
    try:
        return await app_settings.get(db, app_settings.SHORTS_FEED_UNSEEN_FIRST)
    except app_settings.AppSettingError:
        return False


@router.get("/shorts", response_model=ShortsListResponse)
async def list_shorts(
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    character_id: int | None = None,
    #: 칩 key(`GET /characters/categories`). 없으면 전체. 앱 전체 피드에만 쓴다.
    category: Annotated[str | None, Query(max_length=50)] = None,
    locale: ContentLocale | None = Query(default=None, description="Authored content locale; defaults to the account language"),
    db: AsyncSession = Depends(get_db),
    member_id: int | None = Depends(get_optional_member_id),
):
    decoded = decode_cursor(cursor) if cursor else None
    blocked = await moderation.blocked_character_ids(db, member_id)
    # 게스트에게도 목록은 다 준다.
    #
    # 예전에는 여기서 세 편으로 잘랐다. 그런데 앱의 쇼츠 격자는 목록이 짧으면 같은 편을
    # 반복해 채우므로, 세 편이 네 줄로 깔려 고장난 화면처럼 보였다. 무엇을 놓치는지조차
    # 알 수 없으니 가입할 이유도 약해진다.
    #
    # 시청 제한(세 편)은 앱이 센다 — 펼쳐서 본 편만 세고 네 번째에 가입을 청한다
    # (iOS `GuestShortsGate`, 같은 값 3). 목록을 보여 주는 것과 보게 해 주는 것은 다르다.
    guest = await guest_limits.is_guest(db, member_id)
    if client_is_web() and character_id is None:
        # 웹 전체 피드는 유료 편을 무료 3~4편마다 하나씩 끼운다(`shorts.interleave`).
        # 앱과 프로필의 캐릭터별 목록은 예전 순서 그대로다.
        rows, next_cursor = await get_web_mixed_shorts(
            db,
            cursor=decoded,
            seed=mix_seed(member_id),
            limit=limit,
            excluded_character_ids=blocked,
            adult=await viewer_lists_adult_items(db),
        )
    elif character_id is None and (
        is_rank_cursor(decoded) or (decoded is None and await _unseen_first(db))
    ):
        # 앱 전체 피드: 안 본 편 먼저, 본 편은 맨 아래(`shorts.feed_rank`). 스위치를 끈 뒤에도
        # 이 순서로 받던 다음 장은 같은 순서로 마저 준다 — 중간에 순서가 갈리면 편이 겹치거나 빠진다.
        rows, next_cursor = await ranked_shorts(
            db,
            member_id=member_id,
            cursor=decoded,
            limit=limit,
            excluded_character_ids=blocked,
            adult=await viewer_lists_adult_items(db),
            category=category,
        )
    else:
        rows, next_cursor = await get_shorts(
            db,
            cursor=decoded,
            limit=limit,
            excluded_character_ids=blocked,
            character_id=character_id,
            adult=await viewer_lists_adult_items(db),
            category=category,
        )
    # 앱에서 숨긴 파일의 편은 앱 응답에서 뺀다(웹은 그대로). 같은 파일의 갤러리 글도 함께 빠진다.
    hidden = await app_hidden_media_ids(db, [s.media_id for s in rows])
    if hidden:
        rows = [s for s in rows if s.media_id not in hidden]
    liked = await liked_shorts_ids(db, member_id, [s.id for s in rows]) if member_id else set()
    media_ids = [s.media_id for s in rows]
    urls = await shorts_video_urls(db, media_ids)
    thumbs = await shorts_thumbnail_urls(db, media_ids)
    blurred = await blurred_thumb_urls(db, media_ids)
    variants = await shorts_variant_urls(db, media_ids)
    kinds = await shorts_media_types(db, media_ids)
    sizes = await shorts_dimensions(db, media_ids)
    photos = await profile_photo_urls(db, [s.character_id for s in rows])
    content_locale = await resolve_content_locale(db, locale, member_id)
    profile_fields = await localized_profile_fields(
        db, [s.character_id for s in rows], content_locale
    )
    shorts_ids = [s.id for s in rows]
    entitled = await member_shorts_entitlements(
        db, member_id=member_id, shorts_ids=shorts_ids
    )
    offers = await primary_shorts_offers(db, shorts_ids)
    # 해외 접속자 무료면 `entitled` 가 이미 전부이고, 가격은 0 으로 낸다.
    free = await viewer_pays_nothing(db)

    # 성인 등급은 **편 자체의 등급과 캐릭터 등급 중 센 쪽**이다. 예전에는 캐릭터 등급만 실어
    # 보내서, 전체 이용가 캐릭터의 성인용 편(이서연·이하은의 몇 편)이 ALL 로 나갔다 — 웹이
    # 흐리지 못했고 인증 전의 방문자도 그대로 볼 수 있었다. 인증 성인이 아니면 원본도 안 준다.
    sees_adult = await viewer_sees_adult(db, member_id)
    lock_reason = None if sees_adult else await adult_lock_reason(db, member_id)

    def rating_of(s: Shorts) -> str:
        character_rating = s.character.audience_rating if s.character else AUDIENCE_ALL
        return (
            AUDIENCE_ADULT
            if AUDIENCE_ADULT in (s.audience_rating, character_rating)
            else AUDIENCE_ALL
        )

    def playable(s: Shorts) -> bool:
        if rating_of(s) == AUDIENCE_ADULT and not sees_adult:
            return False
        return s.access_tier != ContentAccessTier.PAID or s.id in entitled

    def preview(s: Shorts) -> str | None:
        # 못 보는 편(성인 인증 전·유료 미구매)에는 흐린 사본만 준다. 흐린 사본이 없으면
        # 아무것도 안 준다 — 원본 썸네일로 떨어지면 인증·구매 없이 원본이 보인다.
        return thumbs.get(s.media_id) if playable(s) else blurred.get(s.media_id)

    items = [
        ShortsItem(
            id=s.id,
            character_id=s.character_id,
            character_name=profile_fields.get(s.character_id, {}).get("name") or (s.character.name if s.character else None),
            handle=s.character.handle if s.character else None,
            audience_rating=rating_of(s),
            profile_photo_url=photos.get(s.character_id),
            caption=localized_caption(s.caption, content_locale),
            sound=s.sound,
            media_id=s.media_id,
            media_type=kinds.get(s.media_id, "video"),
            video_url=urls.get(s.media_id) if playable(s) else None,
            thumbnail_url=preview(s),
            variants=variants.get(s.media_id, {}) if playable(s) else {},
            width=(sizes.get(s.media_id) or (None, None))[0],
            height=(sizes.get(s.media_id) or (None, None))[1],
            like_count=s.like_count,
            comment_count=s.comment_count,
            liked=s.id in liked,
            is_paid=s.access_tier == ContentAccessTier.PAID,
            locked=s.access_tier == ContentAccessTier.PAID and s.id not in entitled,
            unlocked=s.access_tier != ContentAccessTier.PAID or s.id in entitled,
            product_id=offers[s.id].id if s.id in offers else None,
            price_version=offers[s.id].price_version if s.id in offers else None,
            unlock_cost=(
                0
                if free and s.access_tier == ContentAccessTier.PAID
                else (offers[s.id].credit_price if s.id in offers else s.unlock_cost)
            ),
            created_at=s.created_at,
            lock_reason=(
                lock_reason if rating_of(s) == AUDIENCE_ADULT and not sees_adult else None
            ),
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
    shorts = await db.get(Shorts, shorts_id)
    if shorts is not None:
        await require_character(
            db, character_id=shorts.character_id, member_id=member_id
        )
        try:
            await require_audience_access(
                db, audience_rating=shorts.audience_rating, member_id=member_id
            )
        except ContentAccessDenied as exc:
            raise access_denied(exc) from exc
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
    shorts = await db.get(Shorts, shorts_id)
    if shorts is not None:
        await require_character(
            db, character_id=shorts.character_id, member_id=member_id
        )
        try:
            await require_audience_access(
                db, audience_rating=shorts.audience_rating, member_id=member_id
            )
        except ContentAccessDenied as exc:
            raise access_denied(exc) from exc
    count = await unlike_shorts(db, member_id=member_id, shorts_id=shorts_id)
    if count is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="쇼츠를 찾을 수 없습니다.")
    await db.commit()
    return LikeResponse(liked=False, like_count=count)


@router.post("/shorts/{shorts_id}/view", status_code=status.HTTP_204_NO_CONTENT)
async def view(
    shorts_id: int,
    db: AsyncSession = Depends(get_db),
    member_id: int = Depends(get_required_member_id),
):
    """펼쳐 본 편을 남긴다. 피드 순서(안 본 편 먼저)에만 쓴다 — 볼 권한은 묻지 않는다.

    같은 편을 두 번 보내도 된다. 동시에 두 번 와서 먼저 들어간 행과 부딪히면 그대로 둔다.
    """
    try:
        found = await record_view(db, member_id=member_id, shorts_id=shorts_id)
        await db.commit()
    except IntegrityError:
        await db.rollback()
        found = True
    if not found:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="쇼츠를 찾을 수 없습니다.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
