from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.member import Member
from app.models.member.member_social_auth import MemberSocialAuth


async def get_or_create_social_member(
    db: AsyncSession,
    *,
    social_type: str,
    social_id: str,
    email: str | None,
    nickname: str | None,
) -> tuple[Member, bool]:
    """소셜 로그인 identity로 Member를 조회하거나 생성한다. (member, is_new_user) 반환."""
    link = await db.scalar(
        select(MemberSocialAuth).where(
            MemberSocialAuth.social_type == social_type,
            MemberSocialAuth.social_account == social_id,
        )
    )
    if link is not None:
        member = await db.get(Member, link.member_id)
        if email and not member.email:
            member.email = email
        if nickname and not member.nickname:
            member.nickname = nickname
        await db.flush()
        return member, False

    member = Member(status="active", email=email, nickname=nickname)
    db.add(member)
    await db.flush()
    db.add(
        MemberSocialAuth(member_id=member.id, social_type=social_type, social_account=social_id)
    )
    await db.flush()
    return member, True
