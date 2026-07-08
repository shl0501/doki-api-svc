from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.shorts.shorts import Shorts
from app.models.shorts.shorts_like import ShortsLike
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
