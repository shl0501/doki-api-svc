from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.services.content_access import audience_filter


async def follow(db: AsyncSession, *, member_id: int, character_id: int) -> bool:
    """팔로우 (멱등). 성공 시 True, 캐릭터 없으면 False.

    팔로우 관계는 character_follow 행으로만 기록한다(팔로워 캐시 카운터 없음).
    이미 팔로우 중이면 중복 삽입하지 않는다.
    """
    character = await db.get(Character, character_id)
    if character is None:
        return False
    exists = await db.scalar(
        select(CharacterFollow.id).where(
            CharacterFollow.member_id == member_id,
            CharacterFollow.character_id == character_id,
        )
    )
    if exists is None:
        db.add(CharacterFollow(member_id=member_id, character_id=character_id))
        await db.flush()
    return True


async def unfollow(db: AsyncSession, *, member_id: int, character_id: int) -> bool:
    """언팔로우 (멱등). 성공 시 True, 캐릭터 없으면 False."""
    character = await db.get(Character, character_id)
    if character is None:
        return False
    row = await db.scalar(
        select(CharacterFollow).where(
            CharacterFollow.member_id == member_id,
            CharacterFollow.character_id == character_id,
        )
    )
    if row is not None:
        await db.delete(row)
        await db.flush()
    return True


async def list_following(
    db: AsyncSession, member_id: int, *, adult: bool = False
) -> list[Character]:
    stmt = (
        select(Character)
        .join(CharacterFollow, CharacterFollow.character_id == Character.id)
        .where(
            CharacterFollow.member_id == member_id,
            audience_filter(adult=adult),
        )
        .order_by(CharacterFollow.id.desc())
    )
    return list(await db.scalars(stmt))
