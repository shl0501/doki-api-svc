"""홈 캐릭터 순위 — 이번 주 인기(통화 수)와 지난주 대비 변동.

순위 표는 따로 두지 않는다. 캐릭터가 수십 명이라 요청마다 통화 기록을 세도 가볍고, 기준을
바꾸려면 이 파일만 고치면 된다(앱 심사 없이).

- 이번 주: 지금부터 7일 전까지 시작한 통화(`video_chatting.started_at`) 수
- 지난주: 그 앞 7일
- 같은 수면 지난주가 많은 쪽, 그것도 같으면 나중에 들어온 캐릭터(id 큰 쪽)가 앞
- 변동(`rank_change`): 지난주 순위 - 이번 주 순위. 위로 올라가면 양수. 지난주 통화가 없으면 None
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.character.character import Character
from app.models.chatting.video_chatting import VideoChatting

WEEK = timedelta(days=7)


@dataclass(frozen=True, slots=True)
class Rank:
    rank: int
    change: int | None


async def _call_counts(
    db: AsyncSession, ids: list[int], start: datetime, end: datetime
) -> dict[int, int]:
    if not ids:
        return {}
    rows = await db.execute(
        select(VideoChatting.character_id, func.count())
        .where(
            VideoChatting.character_id.in_(ids),
            VideoChatting.started_at >= start,
            VideoChatting.started_at < end,
        )
        .group_by(VideoChatting.character_id)
    )
    return {cid: int(n) for cid, n in rows}


def _order(ids: list[int], score: dict[int, int], tie: dict[int, int]) -> list[int]:
    return sorted(ids, key=lambda cid: (-score.get(cid, 0), -tie.get(cid, 0), -cid))


async def rank_characters(
    db: AsyncSession, rows: list[Character], *, now: datetime | None = None
) -> tuple[list[Character], dict[int, Rank]]:
    """[rows] 를 이번 주 순위대로 줄 세우고 캐릭터 id → 순위·변동을 준다.

    순위는 넘겨받은 [rows] 안에서 매긴다 — 칩(남자·여자 …)으로 거른 목록이면 그 안의 순위다.
    """
    now = now or datetime.now(timezone.utc)
    ids = [c.id for c in rows]
    this_week = await _call_counts(db, ids, now - WEEK, now)
    last_week = await _call_counts(db, ids, now - 2 * WEEK, now - WEEK)
    ordered = _order(ids, this_week, last_week)
    before = {cid: i + 1 for i, cid in enumerate(_order(ids, last_week, {}))}
    ranks = {
        cid: Rank(
            rank=i + 1,
            change=(before[cid] - (i + 1)) if last_week.get(cid) else None,
        )
        for i, cid in enumerate(ordered)
    }
    by_id = {c.id: c for c in rows}
    return [by_id[cid] for cid in ordered], ranks


def daily_pick(ids: list[int], *, now: datetime | None = None) -> int | None:
    """오늘(한국 시각 날짜)의 한 명. 날마다 다음 사람으로 넘어가고, 같은 날은 누구에게나 같다."""
    if not ids:
        return None
    now = now or datetime.now(timezone.utc)
    day = (now + timedelta(hours=9)).date().toordinal()
    pool = sorted(ids)
    return pool[day % len(pool)]
