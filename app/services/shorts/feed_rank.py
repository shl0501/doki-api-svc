"""앱 전체 쇼츠 피드의 순서 — 안 본 편 먼저, 본 편은 맨 아래.

`shorts.feed_unseen_first` 가 켜져 있을 때만 쓴다. 꺼져 있으면 피드는 예전처럼
`sort_order`·최신순(`service.get_shorts`)이다.

## 순서

1. **고정한 편**(`sort_order > 0`): 운영자가 올린 편. 봤든 안 봤든 맨 위, `sort_order` 큰 순.
2. **안 본 편**: 최신순을 바탕으로 같은 캐릭터가 연달아 오지 않게 번갈아 놓는다.
   한 캐릭터가 한꺼번에 올린 편이 피드 위를 다 차지하지 않게 하려는 것이다.
3. **본 편**: 오래전에 본 것부터. 방금 본 편이 바로 다시 나오지 않는다.

## 페이지

순서는 목록 전체를 보고 정하므로 커서는 위치(`rank`)와 첫 장을 만든 시각(`at`)을 담는다.
다음 장은 그 시각까지의 시청 기록으로 같은 순서를 다시 만든다 — 스크롤하는 사이에 본 편 때문에
순서가 바뀌어 같은 편이 두 번 나오거나 건너뛰지 않게.
쇼츠는 수십 편이라 전체를 읽어도 가볍다. `MAX_FEED` 를 넘는 뒤쪽은 피드에 안 나온다.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.shorts.shorts import Shorts
from app.models.shorts.shorts_view import ShortsView
from app.services.common.cursor import encode_cursor
from app.services.shorts.service import _feed_stmt

MAX_FEED = 500


def is_rank_cursor(cursor: dict | None) -> bool:
    return isinstance(cursor, dict) and "rank" in cursor and "at" in cursor


def _spread(rows: list[Shorts]) -> list[Shorts]:
    """앞에서부터 고르되, 바로 앞과 같은 캐릭터면 그다음 다른 캐릭터 편을 먼저 꺼낸다.

    남은 편이 모두 같은 캐릭터면 그대로 잇는다. 각 캐릭터 안의 순서(최신순)는 지켜진다.
    """
    left = list(rows)
    out: list[Shorts] = []
    while left:
        last = out[-1].character_id if out else None
        index = next((i for i, s in enumerate(left) if s.character_id != last), 0)
        out.append(left.pop(index))
    return out


def rank(rows: list[Shorts], seen: dict[int, datetime]) -> list[Shorts]:
    """`rows` 는 `sort_order`·최신순으로 온 피드 전체, `seen` 은 편 id → 마지막으로 본 시각."""
    pinned = [s for s in rows if (s.sort_order or 0) > 0]
    rest = [s for s in rows if (s.sort_order or 0) <= 0]
    unseen = [s for s in rest if s.id not in seen]
    watched = sorted((s for s in rest if s.id in seen), key=lambda s: (seen[s.id], -s.id))
    return pinned + _spread(unseen) + watched


async def ranked_shorts(
    db: AsyncSession,
    *,
    member_id: int | None,
    cursor: dict | None,
    limit: int,
    excluded_character_ids: set[int] | None,
    adult: bool,
    category: str | None = None,
) -> tuple[list[Shorts], str | None]:
    if is_rank_cursor(cursor):
        offset = max(int(cursor["rank"]), 0)
        at = datetime.fromisoformat(str(cursor["at"]))
    else:
        offset = 0
        at = datetime.now(timezone.utc)
    rows = list(
        await db.scalars(
            _feed_stmt(
                after=None,
                excluded_character_ids=excluded_character_ids,
                character_id=None,
                adult=adult,
                category=category,
            ).limit(MAX_FEED)
        )
    )
    seen: dict[int, datetime] = {}
    if member_id is not None and rows:
        found = await db.execute(
            select(ShortsView.shorts_id, ShortsView.last_seen_at).where(
                ShortsView.member_id == member_id,
                ShortsView.shorts_id.in_([s.id for s in rows]),
            )
        )
        for shorts_id, last_seen_at in found:
            if last_seen_at.tzinfo is None:
                last_seen_at = last_seen_at.replace(tzinfo=timezone.utc)
            # 첫 장 뒤에 본 편은 이 스크롤에서는 안 본 편으로 둔다(위 '페이지').
            if last_seen_at <= at:
                seen[shorts_id] = last_seen_at
    ordered = rank(rows, seen)
    page = ordered[offset : offset + limit]
    next_cursor = None
    if offset + limit < len(ordered):
        next_cursor = encode_cursor({"rank": offset + limit, "at": at.isoformat()})
    return page, next_cursor


async def record_view(db: AsyncSession, *, member_id: int, shorts_id: int) -> bool:
    """본 기록을 남긴다. 처음 보면 행을 만들고, 다시 보면 `last_seen_at` 만 고친다. 편이 없으면 False."""
    if await db.get(Shorts, shorts_id) is None:
        return False
    now = datetime.now(timezone.utc)
    row = await db.get(ShortsView, (member_id, shorts_id))
    if row is None:
        db.add(ShortsView(member_id=member_id, shorts_id=shorts_id, first_seen_at=now, last_seen_at=now))
    else:
        row.last_seen_at = now
    await db.flush()
    return True
