"""사용자에게서 들어온 것과 우리가 내보낸 것을 남긴다.

**요청 경로를 붙잡지 않는다.** 기록하는 쪽은 큐에 던지고 끝내고, 워커 하나가
모아서 쓴다. 로깅 때문에 응답이 늦어지면 그건 관측이 아니라 부하다.

두 곳에 쓴다.

- **DB**(`event_log`) — 나중에 질의할 것. "어제 이 사람이 무슨 말을 했나",
  "어떤 캐릭터가 제일 오래 걸리나" 같은 것.
- **stdout JSON** — 지금 흐름을 눈으로 보는 것. 나중에 로그 수집기를 붙이면
  이 줄이 그대로 올라간다.

큐가 넘치면 **버린다**. 로그를 지키자고 통화를 세우지 않는다 — 버린 개수만
따로 세어 남긴다.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from datetime import datetime, timezone
from typing import Any
from app.services.common.db_work_budget import db_work_session

logger = logging.getLogger("dokilabs.event")

#: 워커가 못 따라갈 때 쌓아 둘 한도. 넘으면 버린다.
QUEUE_MAX = 2000
#: 한 번에 DB 로 밀어 넣을 개수.
BATCH = 50
#: 이 시간(초)만큼 조용하면 모인 것만이라도 쓴다.
FLUSH_INTERVAL = 1.0

_queue: asyncio.Queue[dict[str, Any]] | None = None
_worker: asyncio.Task | None = None
_dropped = 0


def record(
    kind: str,
    *,
    member_id: int | None = None,
    character_id: int | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """이벤트 하나. **어디서 불러도 즉시 반환한다.**"""
    global _dropped
    if _queue is None:
        return
    event = {
        "at": datetime.now(timezone.utc).isoformat(),
        "kind": kind,
        "member_id": member_id,
        "character_id": character_id,
        "detail": detail or {},
    }
    try:
        _queue.put_nowait(event)
    except asyncio.QueueFull:
        _dropped += 1
        if _dropped % 100 == 1:
            logger.warning("event.dropped 총 %d건 — 워커가 못 따라간다", _dropped)


async def _drain() -> None:
    """큐를 비워 DB 와 stdout 으로 보낸다."""
    from app.db.session import AsyncSessionLocal
    from app.models import EventLog

    assert _queue is not None
    batch: list[dict[str, Any]] = []
    while True:
        try:
            timeout = FLUSH_INTERVAL if batch else None
            event = await asyncio.wait_for(_queue.get(), timeout=timeout)
            batch.append(event)
            if len(batch) < BATCH:
                continue
        except TimeoutError:
            pass
        except asyncio.CancelledError:
            break

        if not batch:
            continue
        rows, done = batch, batch
        batch = []
        for e in done:
            logger.info("%s", json.dumps(e, ensure_ascii=False))
        try:
            async with db_work_session(session_factory=AsyncSessionLocal) as db:
                db.add_all(
                    EventLog(
                        kind=e["kind"],
                        member_id=e["member_id"],
                        character_id=e["character_id"],
                        detail=e["detail"],
                    )
                    for e in rows
                )
                await db.commit()
        except Exception:  # noqa: BLE001 — 기록 실패로 서비스를 세우지 않는다
            logger.warning("event.persist_failed %d건", len(rows), exc_info=True)

    # 종료 중이다. 남은 것을 마저 쓴다.
    if batch:
        with contextlib.suppress(Exception):
            async with db_work_session(session_factory=AsyncSessionLocal) as db:
                db.add_all(
                    EventLog(
                        kind=e["kind"],
                        member_id=e["member_id"],
                        character_id=e["character_id"],
                        detail=e["detail"],
                    )
                    for e in batch
                )
                await db.commit()


def start() -> None:
    """앱이 뜰 때 한 번. 큐와 워커를 세운다."""
    global _queue, _worker
    if _worker is not None and not _worker.done():
        return
    _queue = asyncio.Queue(maxsize=QUEUE_MAX)
    _worker = asyncio.create_task(_drain())


async def stop() -> None:
    """앱이 내려갈 때. 남은 것을 쓰고 끝낸다."""
    global _worker
    if _worker is None:
        return
    _worker.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await _worker
    _worker = None
