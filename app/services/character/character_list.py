from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.services import app_settings
from app.services.common.cursor import encode_cursor
from app.services.content_access import audience_filter


async def list_characters(
    db: AsyncSession,
    *,
    query: str | None = None,
    cursor_id: int | None = None,
    limit: int = 20,
    adult: bool = False,
) -> tuple[list[Character], str | None]:
    stmt = select(Character).where(
        Character.is_active.is_(True), audience_filter(adult=adult)
    )
    # 자산이 덜 준비된 캐릭터는 목록·검색에서 뺀다(`character.hidden_ids`).
    hidden = await app_settings.get(db, app_settings.HIDDEN_CHARACTER_IDS)
    if hidden:
        stmt = stmt.where(Character.id.notin_(hidden))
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
