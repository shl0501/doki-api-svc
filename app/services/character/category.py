"""홈 캐릭터 칩(`character_category`).

칩 목록과 칩으로 거른 캐릭터 조건을 한곳에서 정한다. 앱은 받은 칩을 그대로 그리고,
고른 칩의 `key` 를 `GET /characters?category=` 로 돌려보낸다.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.character.character_category import CharacterCategory, CharacterCategoryMember


async def active_categories(db: AsyncSession) -> list[CharacterCategory]:
    return list(
        await db.scalars(
            select(CharacterCategory)
            .where(CharacterCategory.is_active.is_(True))
            .order_by(CharacterCategory.sort_order, CharacterCategory.id)
        )
    )


def in_category(key: str) -> ColumnElement[bool]:
    """이 칩에 넣은 캐릭터. 꺼진 칩이나 없는 key 면 아무도 걸리지 않는다 —

    앱이 들고 있던 옛 칩을 눌러도 엉뚱한 전체 목록 대신 빈 목록이 간다.
    """
    return exists(
        select(CharacterCategoryMember.character_id)
        .join(CharacterCategory, CharacterCategory.id == CharacterCategoryMember.category_id)
        .where(
            CharacterCategoryMember.character_id == Character.id,
            CharacterCategory.key == key,
            CharacterCategory.is_active.is_(True),
        )
    )
