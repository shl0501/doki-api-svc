"""요청의 콘텐츠 언어를 고른다 — 프로필·탐색이 같은 순서를 쓴다.

쿼리 `locale` → 로그인 회원의 `content_locale` → `ko`. 캐릭터가 말하는 언어와 같은
축이며 화면 언어(`preferred_locale`)와는 다르다(ADR-0023, ADR-0029).
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.content_locale import DEFAULT_CONTENT_LOCALE
from app.models.member.member import Member


async def resolve_content_locale(db: AsyncSession, locale: str | None, member_id: int | None) -> str:
    content_locale = locale
    if content_locale is None and member_id is not None:
        content_locale = await db.scalar(select(Member.content_locale).where(Member.id == member_id))
    return content_locale or DEFAULT_CONTENT_LOCALE
