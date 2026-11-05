from sqlalchemy.ext.asyncio import AsyncSession

from app.services.character.errors import CharacterNotFound
from app.services.content_access import (
    require_character_access,
    require_character_ref_access,
)
from app.services.viewer import Viewer


async def require_character(
    db: AsyncSession,
    *,
    character_id: int,
    member_id: int | None,
    viewer: Viewer | None = None,
):
    character = await require_character_access(
        db, character_id=character_id, member_id=member_id, viewer=viewer
    )
    if character is None:
        raise CharacterNotFound()
    return character


async def require_character_ref(
    db: AsyncSession, *, character_ref: str, member_id: int | None
):
    character = await require_character_ref_access(
        db, character_ref=character_ref, member_id=member_id
    )
    if character is None:
        raise CharacterNotFound()
    return character
