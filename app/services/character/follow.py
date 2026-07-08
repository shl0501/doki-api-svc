from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow


async def follow(db: AsyncSession, *, member_id: int, character_id: int) -> int | None:
    """팔로우 (멱등). 갱신된 follower_count 반환, 캐릭터 없으면 None.

    total_follower는 character_follow row 존재 여부와 별개로 이미 값을 가질 수 있는
    캐시 카운터이므로(예: 레거시 데이터), 매번 전체 COUNT로 덮어쓰지 않고 실제로
    row가 추가/삭제될 때만 델타(+1/-1)를 적용한다.
    """
    character = await db.get(Character, character_id)
    if character is None:
        return None
    exists = await db.scalar(
        select(CharacterFollow.id).where(
            CharacterFollow.member_id == member_id,
            CharacterFollow.character_id == character_id,
        )
    )
    if exists is None:
        db.add(CharacterFollow(member_id=member_id, character_id=character_id))
        character.total_follower = int(character.total_follower or 0) + 1
        await db.flush()
    return character.total_follower


async def unfollow(db: AsyncSession, *, member_id: int, character_id: int) -> int | None:
    character = await db.get(Character, character_id)
    if character is None:
        return None
    row = await db.scalar(
        select(CharacterFollow).where(
            CharacterFollow.member_id == member_id,
            CharacterFollow.character_id == character_id,
        )
    )
    if row is not None:
        await db.delete(row)
        character.total_follower = max(0, int(character.total_follower or 0) - 1)
        await db.flush()
    return character.total_follower


async def list_following(db: AsyncSession, member_id: int) -> list[Character]:
    stmt = (
        select(Character)
        .join(CharacterFollow, CharacterFollow.character_id == Character.id)
        .where(CharacterFollow.member_id == member_id)
        .order_by(CharacterFollow.id.desc())
    )
    return list(await db.scalars(stmt))
