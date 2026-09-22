from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.content_locale import ContentLocale
from app.models.member.member import Member


async def update_content_locale(
    db: AsyncSession, member_id: int, *, content_locale: ContentLocale,
) -> Member | None:
    """본인 계정의 콘텐츠 언어만 저장한다."""
    member = await db.get(Member, member_id)
    if member is None:
        return None
    member.content_locale = content_locale
    await db.commit()
    await db.refresh(member)
    return member
