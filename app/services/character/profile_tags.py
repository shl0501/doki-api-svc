"""캐릭터 해시태그 — 프로필 카드의 언어별 `tags` 를 고르고 검사한다.

앱·웹은 `tags` 를 `#칩` 으로 그리고, 비어 있으면 한국어 `hobby` 에서 낱말을 뽑아 쓴다.
태그는 언어마다 프로필 카드(`character_profile_card.tags`)에 적는다. 요청한 언어의 카드에
태그가 없으면 한국어 카드 태그로 떨어진다.
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_profile_card import CharacterProfileCard
from app.models.member.content_locale import DEFAULT_CONTENT_LOCALE

MAX_TAGS = 4
MAX_TAG_LENGTH = 12
# 마이그레이션 133 의 CHECK 와 같은 규칙: 1~12자, `#` 없음, 공백만인 낱말 금지.
_TAG_PATTERN = re.compile(r"[^#]{1,%d}" % MAX_TAG_LENGTH)


def tag_problem(tags: object) -> str | None:
    """태그 목록이 규칙에 맞지 않으면 그 이유를, 맞으면 None 을 돌려준다."""
    if tags is None:
        return None
    if not isinstance(tags, list):
        return "tags must be a list"
    if len(tags) > MAX_TAGS:
        return f"at most {MAX_TAGS} tags"
    for tag in tags:
        if not isinstance(tag, str) or not tag.strip():
            return "tags must be non-empty strings"
        if not _TAG_PATTERN.fullmatch(tag):
            return f"tag must be 1..{MAX_TAG_LENGTH} chars without '#': {tag!r}"
    if len(set(tags)) != len(tags):
        return "duplicate tag"
    return None


async def tags_by_character(
    db: AsyncSession, character_ids: list[int], locale: str
) -> dict[int, list[str]]:
    """캐릭터별 태그. 요청한 언어 카드 → 한국어 카드 순으로 처음 비어 있지 않은 것."""
    if not character_ids:
        return {}
    rows = await db.execute(
        select(CharacterProfileCard.character_id, CharacterProfileCard.locale, CharacterProfileCard.tags).where(
            CharacterProfileCard.character_id.in_(character_ids),
            CharacterProfileCard.locale.in_({locale, DEFAULT_CONTENT_LOCALE}),
        )
    )
    by_character: dict[int, dict[str, list[str]]] = {}
    for character_id, card_locale, tags in rows.all():
        if tags:
            by_character.setdefault(character_id, {})[card_locale] = list(tags)[:MAX_TAGS]
    return {
        character_id: sets.get(locale) or sets[DEFAULT_CONTENT_LOCALE]
        for character_id, sets in by_character.items()
        if sets.get(locale) or sets.get(DEFAULT_CONTENT_LOCALE)
    }
