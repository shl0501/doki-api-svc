from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_media import CharacterMedia, ProfileUsage
from app.models.character.character_swipe import CharacterSwipe
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.services import storage
from app.services.character.character_list import listed_filter
from app.services.character.availability import call_enabled_for_client
from app.services.common.cursor import encode_cursor
from app.services.content_access import audience_filter
from app.services.character.profile_tags import tags_by_character
from app.services.character.profile_fields import localized_profile_fields
from app.services.character.partner import partner_for_gender
from app.services.media.tags import tags_for_media_ids
from app.services.media.thumbs import thumb_urls
from app.models.member.content_locale import DEFAULT_CONTENT_LOCALE


async def _media_key_map(
    db: AsyncSession, character_ids: list[int], usage_type: str
) -> dict[int, tuple[str, int]]:
    """캐릭터별 (file key, media_id)를 content_order 순 첫 미디어로 반환."""
    if not character_ids:
        return {}
    rows = await db.execute(
        select(CharacterMedia.character_id, FileStore.key, CharacterMedia.media_id)
        .join(Media, Media.id == CharacterMedia.media_id)
        .join(
            FileStore,
            (FileStore.media_id == Media.id) & (FileStore.variant_type == "original"),
        )
        .where(
            CharacterMedia.character_id.in_(character_ids),
            CharacterMedia.usage_type == usage_type,
        )
        .order_by(CharacterMedia.character_id, CharacterMedia.content_order, CharacterMedia.id)
    )
    out: dict[int, tuple[str, int]] = {}
    for cid, key, media_id in rows.all():
        out.setdefault(cid, (key, media_id))  # 첫 행만
    return out


async def _variant_urls(
    db: AsyncSession, media_ids: list[int]
) -> dict[int, dict[str, str]]:
    """media_id -> {변형 이름: URL}. 재생 가능한 것만 추린다.

    카드 배경은 프로필 영상을 그대로 트는데, 원본이 10~30MB 라 느린 회선에서는 버겁다.
    압축본(standard)을 함께 내려보내 클라이언트가 고르게 한다. 썸네일·역재생본은
    재생 대상이 아니므로 뺀다.
    """
    if not media_ids:
        return {}
    playable = ("original", "hq", "standard", "low")
    rows = await db.execute(
        select(FileStore.media_id, FileStore.variant_type, FileStore.key).where(
            FileStore.media_id.in_(media_ids), FileStore.variant_type.in_(playable)
        )
    )
    out: dict[int, dict[str, str]] = {}
    for media_id, variant, key in rows.all():
        out.setdefault(media_id, {})[variant] = storage.media_url(key)
    return out


async def list_explore(
    db: AsyncSession,
    *,
    cursor_id: int | None = None,
    limit: int = 20,
    excluded_character_ids: set[int] | None = None,
    adult: bool = False,
    locale: str = DEFAULT_CONTENT_LOCALE,
    web: bool = False,
    adult_lock_reason: str | None = None,
    strip_locked_media: bool = False,
    member_id: int | None,
) -> tuple[list[dict], str | None]:
    """탐색 피드: 캐릭터를 id 순으로, 신상·영상·태그와 함께 반환.

    앱은 explore_video 가 있는 켠 캐릭터만 싣는다(바뀌지 않았다). 웹은 켜지 않은 캐릭터와
    탐색 영상이 없는 캐릭터도 싣는다(`character.hidden_ids` 는 웹도 뺀다) — 웹 카드는 영상이 없으면 대표 사진을, 사진도 없으면 빈 배경을 그린다.
    어떤 캐릭터를 올리는지는 목록과 같은 `listed_filter` 가 정한다.

    `adult_lock_reason` 이 있으면(이 회원이 성인 항목을 못 연다) 성인 캐릭터 카드를 `locked` 로
    표시한다. `strip_locked_media`(웹이 아닌 요청)면 잠긴 카드에서 탐색 영상·화질 변형·원본 사진을
    빼고 얼굴 축소본(`profile_photo_thumbnail_url`)만 남긴다 — 웹은 오늘처럼 받아 흐림을 그린다.

    반환: (카드 dict 목록, next_cursor)
    """
    stmt = select(Character).where(
        await listed_filter(db, web=web, member_id=member_id),
        audience_filter(adult=adult),
    )
    if not web:
        has_video = select(CharacterMedia.character_id).where(
            CharacterMedia.usage_type == ProfileUsage.EXPLORE_VIDEO
        )
        stmt = stmt.where(Character.id.in_(has_video))
    # 회원이 차단한 캐릭터도 탐색에서 뺀다.
    if excluded_character_ids:
        stmt = stmt.where(Character.id.notin_(excluded_character_ids))
    if cursor_id is not None:
        stmt = stmt.where(Character.id > cursor_id)
    stmt = stmt.order_by(Character.id).limit(limit + 1)

    characters = list(await db.scalars(stmt))
    next_cursor = None
    if len(characters) > limit:
        characters = characters[:limit]
        next_cursor = encode_cursor({"id": characters[-1].id})

    char_ids = [c.id for c in characters]
    videos = await _media_key_map(db, char_ids, ProfileUsage.EXPLORE_VIDEO)
    photos = await _media_key_map(db, char_ids, ProfileUsage.PROFILE_PHOTO)
    # 카드에는 축소본을 깐다. 원본(profile_photo_url)은 2MB PNG 라 웹 첫 화면이 느렸다.
    photo_thumbs = await thumb_urls(db, [m for _, m in photos.values()])
    video_media_ids = [m for _, m in videos.values()]
    tag_map = await tags_for_media_ids(db, video_media_ids)
    # 태그는 프로필 카드(요청 언어 → 한국어)가 먼저다. 카드에 없을 때만 영상 태그를 쓴다.
    card_tags = await tags_by_character(db, char_ids, locale)
    profile_fields = await localized_profile_fields(db, char_ids, locale)
    variant_map = await _variant_urls(db, video_media_ids)

    cards: list[dict] = []
    for c in characters:
        localized = profile_fields.get(c.id, {})
        vkey, vmedia = videos.get(c.id, (None, None))
        pkey, pmedia = photos.get(c.id, (None, None))
        photo_url = storage.media_url(pkey) if pkey else None
        thumb_url = (
            photo_thumbs.get(pmedia, photo_url) if pmedia is not None else photo_url
        )
        locked = adult_lock_reason is not None and c.audience_rating == "ADULT"
        strip = locked and strip_locked_media
        cards.append(
            {
                "id": c.id,
                "name": localized.get("name") or c.name,
                "handle": c.handle,
                "gender": c.gender,
                "partner": partner_for_gender(c.gender),
                "age": c.age,
                "job": localized.get("job") or c.job,
                "height": c.height,
                "description": localized.get("description") or c.description,
                "hobby": localized.get("hobby") or c.hobby,
                "likes": localized.get("likes") or c.likes,
                "tmi": localized.get("tmi") or c.tmi,
                "call_enabled": call_enabled_for_client(c, web_rules=web),
                "audience_rating": c.audience_rating,
                "profile_video_url": None if strip else (storage.media_url(vkey) if vkey else None),
                "profile_photo_url": thumb_url if strip else photo_url,
                # 축소본이 아직 없으면 원본으로 폴백한다. 사진이 없으면 null.
                "profile_photo_thumbnail_url": thumb_url,
                "variants": {} if strip else (variant_map.get(vmedia, {}) if vmedia is not None else {}),
                "locked": locked,
                "lock_reason": adult_lock_reason if locked else None,
                "tags": card_tags.get(c.id)
                or (tag_map.get(vmedia, []) if vmedia is not None else []),
            }
        )
    return cards, next_cursor


async def record_swipe(
    db: AsyncSession, *, member_id: int, character_id: int, action: str
) -> bool:
    """탐색 스와이프 기록(멱등 upsert). 캐릭터 없으면 False.

    (member, character) 조합당 1행. 다시 스와이프하면 action만 갱신한다.
    """
    character = await db.get(Character, character_id)
    if character is None:
        return False
    row = await db.scalar(
        select(CharacterSwipe).where(
            CharacterSwipe.member_id == member_id,
            CharacterSwipe.character_id == character_id,
        )
    )
    if row is None:
        db.add(
            CharacterSwipe(
                member_id=member_id, character_id=character_id, action=action
            )
        )
    else:
        row.action = action
    await db.flush()
    return True
