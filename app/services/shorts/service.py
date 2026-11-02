from sqlalchemy import func, select, update, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.character.character import Character
from app.models.character.character_category import CharacterCategory, CharacterCategoryMember
from app.models.media.access_tier import ContentAccessTier
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.shorts.shorts import Shorts
from app.models.shorts.shorts_like import ShortsLike
from app.services import storage
from app.services.common.cursor import encode_cursor
from app.services.content_access import audience_filter, item_audience_filter
from app.services.shorts.interleave import MixState, interleave, is_mix_cursor


def _feed_stmt(
    *,
    after: tuple[int, int] | None,
    excluded_character_ids: set[int] | None,
    character_id: int | None,
    adult: bool,
    category: str | None = None,
    access_tier: str | None = None,
    exclude_access_tier: str | None = None,
):
    """피드 조회문. 정렬은 `sort_order` 내림차순, 같으면 id 내림차순이고 `after` 다음부터다."""
    stmt = (
        select(Shorts)
        # 비활성 캐릭터의 쇼츠는 피드에서 뺀다. 행은 남겨 둔다 — 다시 열면 돌아온다.
        .join(Character, Character.id == Shorts.character_id)
        .options(selectinload(Shorts.character))
        .where(
            Character.is_active.is_(True),
            # 운영에서 내린 편(유료 콘텐츠 정리 등). 행은 남는다 — 산 사람의 권한도 남는다.
            Shorts.is_active.is_(True),
            audience_filter(adult=adult),
            # 캐릭터는 전체 이용가라도 성인용 편은 뺀다 — 항목 단위 등급.
            item_audience_filter(Shorts.audience_rating, adult=adult),
        )
        .order_by(Shorts.sort_order.desc(), Shorts.id.desc())
    )
    # 차단한 캐릭터의 쇼츠는 그 회원에게 안 나온다. 비활성 숨김과 별개다 —
    # 하나는 서비스가 안 여는 것이고, 하나는 그 사람이 안 보겠다고 한 것이다.
    if excluded_character_ids:
        stmt = stmt.where(Shorts.character_id.notin_(excluded_character_ids))
    # 프로필 "이 캐릭터 영상 탭" 용 필터. 비활성 숨김·차단 제외는 그대로 겹쳐 적용된다.
    if character_id is not None:
        stmt = stmt.where(Shorts.character_id == character_id)
    # 칩(`GET /characters/categories`). 홈 캐릭터 목록과 같은 묶음을 쓴다.
    if category is not None:
        stmt = stmt.where(
            Shorts.character_id.in_(
                select(CharacterCategoryMember.character_id)
                .join(CharacterCategory, CharacterCategory.id == CharacterCategoryMember.category_id)
                .where(CharacterCategory.key == category, CharacterCategory.is_active.is_(True))
            )
        )
    if after is not None:
        stmt = stmt.where(tuple_(Shorts.sort_order, Shorts.id) < tuple_(after[0], after[1]))
    if access_tier is not None:
        stmt = stmt.where(Shorts.access_tier == access_tier)
    if exclude_access_tier is not None:
        stmt = stmt.where(Shorts.access_tier != exclude_access_tier)
    return stmt


async def get_shorts(
    db: AsyncSession,
    *,
    cursor: dict | None = None,
    limit: int = 20,
    excluded_character_ids: set[int] | None = None,
    character_id: int | None = None,
    adult: bool = False,
    category: str | None = None,
) -> tuple[list[Shorts], str | None]:
    """피드 한 장. 정렬은 `sort_order` 내림차순, 같으면 최신(id 내림차순)이다.

    ## 왜 id 만으로 자르지 않는가

    예전에는 `id DESC` 하나로 정렬하고 커서도 `id < ?` 였다. 순서를 손으로 정할 수
    있게 되면서 그 커서로는 페이지가 어긋난다 — 정렬 기준이 둘인데 커서는 하나라,
    `sort_order` 가 큰 뒤쪽 항목이 다음 장에서 다시 나오거나 통째로 건너뛴다.

    그래서 커서에 `(sort_order, id)` 를 함께 담고 **행 값 비교**로 자른다.
    Postgres·SQLite 모두 튜플 비교를 지원하므로 조건이 한 줄로 끝난다.
    """
    after = None
    if cursor is not None:
        # 예전 커서에는 sort_order 가 없다. 그때는 기본값 0 으로 본다 — 손으로 순서를
        # 정하지 않은 목록에서는 예전 커서와 결과가 같다.
        after = (int(cursor.get("sort_order") or 0), int(cursor["id"]))
    stmt = _feed_stmt(
        after=after,
        excluded_character_ids=excluded_character_ids,
        character_id=character_id,
        adult=adult,
        category=category,
    )
    stmt = stmt.limit(limit + 1)
    rows = list(await db.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor(
            {"sort_order": int(rows[-1].sort_order or 0), "id": rows[-1].id}
        )
    return rows, next_cursor


async def get_web_mixed_shorts(
    db: AsyncSession,
    *,
    cursor: dict | None,
    seed: int,
    limit: int = 20,
    excluded_character_ids: set[int] | None = None,
    adult: bool = False,
) -> tuple[list[Shorts], str | None]:
    """웹 전체 피드 한 장 — 유료 편을 무료 편 3~4개마다 하나씩 끼운다(`interleave`).

    `cursor` 가 예전 모양(웹이 배포 직전에 받아 둔 것)이면 처음부터 섞는다 — 받아 둔 장과
    겹칠 수 있지만 클라이언트가 같은 id 를 거른다(`appendUniqueShorts`).
    """
    state = (
        MixState.from_cursor(cursor) if is_mix_cursor(cursor) else MixState.start(seed)
    )
    common = {
        "excluded_character_ids": excluded_character_ids,
        "character_id": None,
        "adult": adult,
    }
    free = list(
        await db.scalars(
            _feed_stmt(
                after=state.free_after, exclude_access_tier=ContentAccessTier.PAID, **common
            ).limit(limit + 1)
        )
    )
    paid = list(
        await db.scalars(
            _feed_stmt(
                after=state.paid_after, access_tier=ContentAccessTier.PAID, **common
            ).limit(limit + 1)
        )
    )
    page = interleave(free, paid, state, limit)
    next_cursor = encode_cursor(page.next_state.to_cursor()) if page.next_state else None
    return page.rows, next_cursor


async def shorts_video_urls(db: AsyncSession, media_ids: list[int]) -> dict[int, str]:
    """media_id -> 재생 URL. 목록이 영상을 실제로 틀 수 있게 원본 variant의 키를 준다.

    media_id만 내려주면 클라이언트가 파일 위치를 알 방법이 없어 재생되지 않는다.
    """
    if not media_ids:
        return {}
    rows = await db.execute(
        select(FileStore.media_id, FileStore.key).where(
            FileStore.media_id.in_(media_ids), FileStore.variant_type == "original"
        )
    )
    return {media_id: storage.media_url(key) for media_id, key in rows.all()}


async def shorts_media_types(db: AsyncSession, media_ids: list[int]) -> dict[int, str]:
    """media_id -> "video" / "image".

    쇼츠는 영상만 있는 자리였는데, 사진 게시글도 쇼츠로 내보내게 되면서 클라이언트가
    무엇을 받았는지 알아야 한다 — 사진을 영상 재생기에 넣으면 검은 화면만 뜬다.
    """
    if not media_ids:
        return {}
    rows = await db.execute(select(Media.id, Media.media_type).where(Media.id.in_(media_ids)))
    return {media_id: (media_type or "video") for media_id, media_type in rows.all()}


async def shorts_dimensions(db: AsyncSession, media_ids: list[int]) -> dict[int, tuple[int, int]]:
    """media_id -> (가로, 세로).

    목록을 원본 비율대로 놓으려면 그림을 받기 전에 크기를 알아야 한다. 받아 보고
    정하면 칸이 다 뜬 뒤에 레이아웃이 한 번 더 튄다.
    """
    if not media_ids:
        return {}
    rows = await db.execute(
        select(FileStore.media_id, FileStore.width, FileStore.height).where(
            FileStore.media_id.in_(media_ids), FileStore.variant_type == "original"
        )
    )
    return {m: (w, h) for m, w, h in rows.all() if w and h}


async def shorts_thumbnail_urls(db: AsyncSession, media_ids: list[int]) -> dict[int, str]:
    """media_id -> 썸네일 URL. 썸네일이 없는 영상은 키가 아예 빠진다.

    목록·그리드는 이 값이 있으면 그림 한 장만 받아 그린다. 없으면 클라이언트가 영상을
    직접 열어 첫 프레임을 쓰는데, 한 화면에 여러 개를 깔 때 그만큼 느려진다.
    """
    if not media_ids:
        return {}
    rows = await db.execute(
        select(FileStore.media_id, FileStore.key).where(
            FileStore.media_id.in_(media_ids), FileStore.variant_type == "thumb"
        )
    )
    return {media_id: storage.media_url(key) for media_id, key in rows.all()}


async def shorts_variant_urls(
    db: AsyncSession, media_ids: list[int]
) -> dict[int, dict[str, str]]:
    """media_id -> {변형 이름: URL}. 회선에 따라 클라이언트가 고른다.

    `original` 은 원본 화질, `standard` 는 압축본이다. 썸네일·역재생본은 재생 대상이
    아니므로 뺀다.
    """
    if not media_ids:
        return {}
    playable = ("hq", "original", "standard", "low")
    rows = await db.execute(
        select(FileStore.media_id, FileStore.variant_type, FileStore.key).where(
            FileStore.media_id.in_(media_ids), FileStore.variant_type.in_(playable)
        )
    )
    out: dict[int, dict[str, str]] = {}
    for media_id, variant, key in rows.all():
        out.setdefault(media_id, {})[variant] = storage.media_url(key)
    return out


async def set_thumbnail(db: AsyncSession, *, media_id: int, key: str, size: int) -> FileStore:
    """썸네일 file_store 행을 만들거나 갱신한다(한 media 에 thumb 은 하나만 둔다)."""
    fs = await db.scalar(
        select(FileStore).where(
            FileStore.media_id == media_id, FileStore.variant_type == "thumb"
        )
    )
    if fs is None:
        fs = FileStore(media_id=media_id, variant_type="thumb", key=key, size_byte=size)
        db.add(fs)
    else:
        fs.key = key
        fs.size_byte = size
    await db.flush()
    return fs


async def create_shorts(
    db: AsyncSession,
    *,
    character_id: int,
    media_id: int,
    caption: str | None = None,
    sound: str | None = None,
) -> Shorts:
    """이미 등록된 media를 쇼츠 피드에 올린다(자산 1 : 배치 N).

    갤러리 게시글로 올린 영상을 그대로 쇼츠에도 태울 수 있게, 파일을 다시 올리지 않고
    media_id만 참조한다. 같은 (character, media)가 이미 있으면 그 행을 돌려준다.
    """
    existing = await db.scalar(
        select(Shorts).where(Shorts.character_id == character_id, Shorts.media_id == media_id)
    )
    if existing is not None:
        if caption is not None:
            existing.caption = caption
        if sound is not None:
            existing.sound = sound
        await db.flush()
        return existing
    row = Shorts(character_id=character_id, media_id=media_id, caption=caption, sound=sound)
    db.add(row)
    await db.flush()
    return row


async def liked_shorts_ids(db: AsyncSession, member_id: int, ids: list[int]) -> set[int]:
    if not ids:
        return set()
    rows = await db.execute(
        select(ShortsLike.shorts_id).where(
            ShortsLike.member_id == member_id, ShortsLike.shorts_id.in_(ids)
        )
    )
    return set(rows.scalars().all())


async def like_shorts(db: AsyncSession, *, member_id: int, shorts_id: int) -> int | None:
    shorts = await db.get(Shorts, shorts_id)
    if shorts is None:
        return None
    exists = await db.scalar(
        select(ShortsLike.id).where(
            ShortsLike.member_id == member_id, ShortsLike.shorts_id == shorts_id
        )
    )
    if exists is None:
        db.add(ShortsLike(member_id=member_id, shorts_id=shorts_id))
        await db.flush()
        await db.execute(
            update(Shorts)
            .where(Shorts.id == shorts_id)
            .values(like_count=func.coalesce(Shorts.like_count, 0) + 1)
        )
        await db.flush()
    return await _like_count(db, shorts_id)


async def unlike_shorts(db: AsyncSession, *, member_id: int, shorts_id: int) -> int | None:
    shorts = await db.get(Shorts, shorts_id)
    if shorts is None:
        return None
    row = await db.scalar(
        select(ShortsLike).where(
            ShortsLike.member_id == member_id, ShortsLike.shorts_id == shorts_id
        )
    )
    if row is not None:
        await db.delete(row)
        await db.flush()
        await db.execute(
            update(Shorts)
            .where(Shorts.id == shorts_id)
            .values(like_count=func.coalesce(Shorts.like_count, 0) - 1)
        )
        await db.flush()
    return await _like_count(db, shorts_id)


async def _like_count(db: AsyncSession, shorts_id: int) -> int:
    # 원자적 UPDATE 후 ORM 객체는 stale이므로 재조회 + coalesce
    val = await db.scalar(select(Shorts.like_count).where(Shorts.id == shorts_id))
    return int(val or 0)
