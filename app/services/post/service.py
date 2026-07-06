from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.models.media.media import Media
from app.models.post.post import Post
from app.models.post.post_like import PostLike
from app.models.post.post_media import PostMedia
from app.services.post.cursor import encode_cursor


async def character_exists(db: AsyncSession, character_id: int) -> bool:
    result = await db.scalar(
        select(Character.id).where(Character.id == character_id)
    )
    return result is not None


async def get_liked_set(
    db: AsyncSession,
    member_id: int,
    post_ids: list[int],
) -> set[int]:
    if not post_ids:
        return set()
    stmt = select(PostLike.post_id).where(
        PostLike.member_id == member_id,
        PostLike.post_id.in_(post_ids),
    )
    result = await db.execute(stmt)
    return set(result.scalars().all())


async def get_posts(
    db: AsyncSession,
    *,
    character_id: int | None = None,
    follow_member_id: int | None = None,
    cursor_payload: dict | None = None,
    limit: int = 20,
) -> tuple[list[Post], str | None]:
    stmt = (
        select(Post)
        .options(
            selectinload(Post.character),
            selectinload(Post.media_links)
            .selectinload(PostMedia.media)
            .selectinload(Media.file_stores),
        )
        .where(Post.visibility == "public")
        .order_by(Post.id.desc())
        .limit(limit + 1)
    )

    if cursor_payload:
        stmt = stmt.where(Post.id < cursor_payload["id"])

    if character_id is not None:
        stmt = stmt.where(Post.character_id == character_id)

    if follow_member_id is not None:
        stmt = stmt.where(
            Post.character_id.in_(
                select(CharacterFollow.character_id).where(
                    CharacterFollow.member_id == follow_member_id
                )
            )
        )

    result = await db.execute(stmt)
    rows = list(result.scalars().unique().all())

    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor({"id": rows[-1].id})
    else:
        next_cursor = None

    return rows, next_cursor
