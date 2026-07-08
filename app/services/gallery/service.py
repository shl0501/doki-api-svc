from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_like import GalleryLike
from app.models.gallery.gallery_media import GalleryMedia
from app.services.common.cursor import encode_cursor


async def get_galleries(
    db: AsyncSession, *, character_id: int, cursor_id: int | None = None, limit: int = 20
) -> tuple[list[Gallery], dict[int, int], str | None]:
    stmt = (
        select(Gallery)
        .options(selectinload(Gallery.media_links))
        .where(Gallery.character_id == character_id)
        .order_by(Gallery.id.desc())
    )
    if cursor_id is not None:
        stmt = stmt.where(Gallery.id < cursor_id)
    stmt = stmt.limit(limit + 1)
    rows = list(await db.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor({"id": rows[-1].id})

    like_counts: dict[int, int] = {}
    if rows:
        result = await db.execute(
            select(GalleryLike.gallery_id, func.count(GalleryLike.id))
            .where(GalleryLike.gallery_id.in_([g.id for g in rows]))
            .group_by(GalleryLike.gallery_id)
        )
        like_counts = {gid: cnt for gid, cnt in result.all()}
    return rows, like_counts, next_cursor


async def liked_gallery_ids(db: AsyncSession, member_id: int, ids: list[int]) -> set[int]:
    if not ids:
        return set()
    rows = await db.execute(
        select(GalleryLike.gallery_id).where(
            GalleryLike.member_id == member_id, GalleryLike.gallery_id.in_(ids)
        )
    )
    return set(rows.scalars().all())


def media_ids_in_order(gallery: Gallery) -> list[int]:
    links = sorted(gallery.media_links, key=lambda m: m.content_order or 0)
    return [m.media_id for m in links]


async def like_gallery(db: AsyncSession, *, member_id: int, gallery_id: int) -> int | None:
    gallery = await db.get(Gallery, gallery_id)
    if gallery is None:
        return None
    exists = await db.scalar(
        select(GalleryLike.id).where(
            GalleryLike.member_id == member_id, GalleryLike.gallery_id == gallery_id
        )
    )
    if exists is None:
        db.add(GalleryLike(member_id=member_id, gallery_id=gallery_id))
        await db.flush()
    return await _count(db, gallery_id)


async def unlike_gallery(db: AsyncSession, *, member_id: int, gallery_id: int) -> int | None:
    gallery = await db.get(Gallery, gallery_id)
    if gallery is None:
        return None
    row = await db.scalar(
        select(GalleryLike).where(
            GalleryLike.member_id == member_id, GalleryLike.gallery_id == gallery_id
        )
    )
    if row is not None:
        await db.delete(row)
        await db.flush()
    return await _count(db, gallery_id)


async def _count(db: AsyncSession, gallery_id: int) -> int:
    count = await db.scalar(
        select(func.count(GalleryLike.id)).where(GalleryLike.gallery_id == gallery_id)
    )
    return int(count or 0)
