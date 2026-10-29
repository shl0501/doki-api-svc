"""목록에도 프로필 카드와 같은 언어별 공개 신상을 제공한다."""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_profile_card import CharacterProfileCard
from app.models.member.content_locale import DEFAULT_CONTENT_LOCALE

PUBLIC_FIELDS = ("name", "tagline", "job", "description", "hobby", "likes", "tmi")


async def localized_profile_fields(
    db: AsyncSession, character_ids: list[int], locale: str
) -> dict[int, dict[str, str]]:
    """요청 언어 → 한국어 카드 순으로 칸마다 선택. 없는 칸은 호출자가 정본을 사용한다."""
    if not character_ids:
        return {}
    rows = (await db.scalars(
        select(CharacterProfileCard).where(
            CharacterProfileCard.character_id.in_(set(character_ids)),
            CharacterProfileCard.locale.in_({locale, DEFAULT_CONTENT_LOCALE}),
        )
    )).all()
    cards: dict[int, dict[str, CharacterProfileCard]] = {}
    for row in rows:
        cards.setdefault(row.character_id, {})[row.locale] = row
    result: dict[int, dict[str, str]] = {}
    for character_id, by_locale in cards.items():
        ordered = [by_locale[code] for code in dict.fromkeys((locale, DEFAULT_CONTENT_LOCALE)) if code in by_locale]
        result[character_id] = {
            field: value for field in PUBLIC_FIELDS
            if (value := next((getattr(row, field) for row in ordered if getattr(row, field)), None))
        }
    return result
