"""캐릭터가 지금 내보낼 준비가 됐는가.

`character.call_enabled` 하나만 본다. 자동 판정(영상이 있으면 켠다)이 아닌 이유는
"영상이 있다"와 "내보낼 준비가 됐다"가 다르기 때문이다 — 유이는 1단계 세트가
온전한데도 대화 콘텐츠가 없어 관계가 오르지 않으므로 막아야 한다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Character


async def call_allowed(db: AsyncSession, character_id: int) -> bool:
    """이 캐릭터로 통화를 열어도 되는가. 없는 캐릭터도 False."""
    enabled = await db.scalar(
        select(Character.call_enabled).where(Character.id == character_id)
    )
    return bool(enabled)
