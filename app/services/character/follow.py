from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow


async def follow(db: AsyncSession, *, member_id: int, character_id: int) -> int | None:
    """팔로우 (멱등). 갱신된 follower_count 반환, 캐릭터 없으면 None.

    total_follower 캐시 갱신은 read-modify-write 드리프트와 NULL→None 반환(500)을
    피하기 위해 원자적 UPDATE + coalesce로 처리한다. 멱등 가드(행 없을 때만 삽입/증가)
    덕에 정상 흐름에선 카운터가 음수로 가지 않는다.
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
        await db.flush()
        await db.execute(
            update(Character)
            .where(Character.id == character_id)
            .values(total_follower=func.coalesce(Character.total_follower, 0) + 1)
        )
        await db.flush()
    return await _follower_count(db, character_id)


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
        await db.flush()
        await db.execute(
            update(Character)
            .where(Character.id == character_id)
            .values(total_follower=func.coalesce(Character.total_follower, 0) - 1)
        )
        await db.flush()
    return await _follower_count(db, character_id)


async def _follower_count(db: AsyncSession, character_id: int) -> int:
    # 원자적 UPDATE 후 ORM 객체가 stale이므로 재조회 + coalesce.
    val = await db.scalar(select(Character.total_follower).where(Character.id == character_id))
    return int(val or 0)


async def list_following(db: AsyncSession, member_id: int) -> list[Character]:
    stmt = (
        select(Character)
        .join(CharacterFollow, CharacterFollow.character_id == Character.id)
        .where(CharacterFollow.member_id == member_id)
        .order_by(CharacterFollow.id.desc())
    )
    return list(await db.scalars(stmt))
