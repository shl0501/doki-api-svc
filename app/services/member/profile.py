from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_follow import CharacterFollow
from app.models.credit.user_credit import UserCredit
from app.models.member.member import Member


@dataclass
class MeResult:
    member: Member
    credit_balance: int
    following_count: int


async def get_me(db: AsyncSession, member_id: int) -> MeResult | None:
    member = await db.get(Member, member_id)
    if member is None:
        return None
    balance = await db.scalar(
        select(func.coalesce(func.sum(UserCredit.total_credit), 0)).where(
            UserCredit.user_id == member_id
        )
    )
    following = await db.scalar(
        select(func.count(CharacterFollow.id)).where(CharacterFollow.member_id == member_id)
    )
    return MeResult(member=member, credit_balance=int(balance or 0), following_count=int(following or 0))


async def update_profile(
    db: AsyncSession,
    member_id: int,
    *,
    nickname: str,
    birth_date,
    gender: str,
) -> Member | None:
    """가입 직후 프로필 저장. 없는 회원이면 None."""
    member = await db.get(Member, member_id)
    if member is None:
        return None
    member.nickname = nickname.strip()
    member.birth_date = birth_date
    member.gender = gender
    await db.commit()
    await db.refresh(member)
    return member


async def update_preferred_locale(
    db: AsyncSession,
    member_id: int,
    *,
    preferred_locale: str,
) -> Member | None:
    """설정의 앱 언어만 갱신한다. 가입 프로필 PATCH와 분리해 부분 갱신을 보장한다."""
    member = await db.get(Member, member_id)
    if member is None:
        return None
    member.preferred_locale = preferred_locale
    await db.commit()
    await db.refresh(member)
    return member
