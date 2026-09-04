from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_chapter import CharacterChapter


async def list_chapters(
    db: AsyncSession, character_id: int
) -> list[CharacterChapter]:
    rows = await db.scalars(
        select(CharacterChapter)
        .where(CharacterChapter.character_id == character_id)
        .order_by(CharacterChapter.number)
    )
    return list(rows)
