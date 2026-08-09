from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.media.file_store import FileStore
from app.models.shorts.shorts import Shorts
from app.models.shorts.shorts_like import ShortsLike
from app.services import storage
from app.services.common.cursor import encode_cursor


async def get_shorts(
    db: AsyncSession, *, cursor_id: int | None = None, limit: int = 20
) -> tuple[list[Shorts], str | None]:
    stmt = select(Shorts).options(selectinload(Shorts.character)).order_by(Shorts.id.desc())
    if cursor_id is not None:
        stmt = stmt.where(Shorts.id < cursor_id)
    stmt = stmt.limit(limit + 1)
    rows = list(await db.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor({"id": rows[-1].id})
    return rows, next_cursor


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
    return {media_id: storage.public_url(key) for media_id, key in rows.all()}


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
