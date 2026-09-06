from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character_chapter import CharacterChapter


async def list_chapters(
    db: AsyncSession, character_id: int
) -> list[CharacterChapter]:
    rows = await db.scalars(
        select(CharacterChapter)
        .where(CharacterChapter.character_id == character_id)
        .order_by(CharacterChapter.number)
    )
    return list(rows)


async def chapter_for_stage(
    db: AsyncSession, character_id: int, stage: int
) -> CharacterChapter | None:
    """이 단계의 사용자가 지금 하는(또는 다음에 열) 챕터(ADR-0017).

    진행의 정본이 이쪽으로 오면서 "어느 챕터냐"를 chat-svc journey 의 카드 상태가 아니라
    **우리 단계와 우리 카탈로그 사본**으로 푼다. 게이트 챕터는 1→2→3 선형이고 단계는 깬
    개수라, 단계 `n` 인 사용자가 도전 중인 것은 `number == n + 1` 이다. 게이트를 다 깼으면
    (`n >= 게이트 개수`) 남는 것은 턴 예산이 없는 통화 챕터다.

    판별자는 `mode` 가 아니라 **턴 예산의 부재**다 — chat-svc 규약(`CLAUDE.md` §9-26)과 같은
    기준이고, ADR-0017 §7 이 이쪽 판별자도 여기로 통일하기로 했다.
    """
    rows = await list_chapters(db, character_id)
    gated = [row for row in rows if row.turn_limit is not None]
    if stage < len(gated):
        return gated[stage]
    free = [row for row in rows if row.turn_limit is None]
    return free[0] if free else None


async def gated_index(
    db: AsyncSession, character_id: int, chapter_uid: uuid.UUID
) -> int | None:
    """이 챕터가 몇 번째 게이트 챕터인가(0-based). 게이트가 아니면 None.

    정산이 단계를 올릴 때 쓴다 — **정산 건수가 아니라 깬 챕터의 번호**가 단계다.
    같은 챕터를 다시 깨도 단계가 더 오르면 안 되기 때문이다(ADR-0017 §3 이 재도전을 열었다).
    """
    rows = await list_chapters(db, character_id)
    gated = [row for row in rows if row.turn_limit is not None]
    for index, row in enumerate(gated):
        if row.chapter_uid == chapter_uid:
            return index
    return None
