"""요청의 콘텐츠 언어를 고른다 — 프로필·탐색이 같은 순서를 쓴다.

쿼리 `locale` → 로그인 회원의 계정 언어에서 도출한 콘텐츠 코드 → `ko`.
쿼리는 이번 조회에만 적용하고 계정 선택을 저장하지 않는다.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.member.content_locale import DEFAULT_CONTENT_LOCALE
from app.services.member.preferences import read_account_locale


async def resolve_content_locale(db: AsyncSession, locale: str | None, member_id: int | None) -> str:
    if locale is not None:
        return locale or DEFAULT_CONTENT_LOCALE
    if member_id is not None:
        account = await read_account_locale(db, member_id)
        if account is not None:
            return account.content_locale
    return DEFAULT_CONTENT_LOCALE
