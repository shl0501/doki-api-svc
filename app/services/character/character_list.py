from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.services.common.cursor import encode_cursor


async def list_characters(
    db: AsyncSession,
    *,
    query: str | None = None,
    cursor_id: int | None = None,
    limit: int = 20,
) -> tuple[list[Character], str | None]:
    stmt = select(Character)
    if query:
        like = f"%{query}%"
        stmt = stmt.where(
            Character.name.ilike(like)
            | Character.handle.ilike(like)
            | Character.description.ilike(like)
        )
    if cursor_id is not None:
        stmt = stmt.where(Character.id > cursor_id)
    stmt = stmt.order_by(Character.id).limit(limit + 1)

    rows = list(await db.scalars(stmt))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor({"id": rows[-1].id})
    return rows, next_cursor
