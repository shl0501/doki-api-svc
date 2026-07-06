from dataclasses import dataclass

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.models.gallery.gallery import Gallery


@dataclass
class CharacterProfileResult:
    character: Character
    gallery_count: int
    is_following: bool | None


async def get_character_profile(
    db: AsyncSession,
    character_id: int,
    member_id: int | None = None,
) -> CharacterProfileResult | None:
    character = await db.get(Character, character_id)
    if not character:
        return None

    gallery_count = await db.scalar(
        select(func.count(Gallery.id)).where(Gallery.character_id == character_id)
    )

    is_following = None
    if member_id is not None:
        is_following = await db.scalar(
            select(
                exists().where(
                    CharacterFollow.character_id == character_id,
                    CharacterFollow.member_id == member_id,
                )
            )
        )

    return CharacterProfileResult(
        character=character,
        gallery_count=gallery_count or 0,
        is_following=is_following,
    )
