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
from app.services.common.db_work_budget import adopt_role, db_work_session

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


def _stdout_fields(event: dict[str, Any]) -> dict[str, Any]:
    """stdout 줄에 최상위 필드로 더 실을 값. `api.request` 만, 켜져 있을 때만.

    메시지 안의 JSON 문자열은 CloudWatch 로그 지표 필터가 필드로 읽지 못한다. 그렇다고
    모든 기록을 펼치면 대화 내용이 담긴 기록까지 최상위로 올라온다. 그래서 내용이 없는
    요청 기록 하나만, 정해 둔 필드만 펼친다(나머지는 포맷터 허용목록이 막는다).
    """
    if event.get("kind") != "api.request":
        return {}
    from app.config import get_settings

    if not get_settings().structured_request_log_enabled:
        return {}
    detail = event.get("detail") or {}
    return {
        "event": "api.request",
        "http_method": detail.get("method"),
        "route": detail.get("path"),
        "status_code": detail.get("status"),
        "duration_ms": detail.get("ms"),
        "request_id": detail.get("request_id"),
        "error_code": detail.get("code"),
    }


async def _persist(rows: list[dict[str, Any]]) -> None:
    """한 묶음을 배경 DB 작업으로 기록한다.

    이 워커는 요청이 아니라 고정 배경 task 이므로 B(배경 동시 점유 상한) 안에서
    연결을 잡아야 한다. role 을 여기서 명시하는 이유는 종료 배출이 다른 곳으로
    옮겨 가더라도 분류가 따라가게 하기 위해서다. 상한을 넘겨 잡으면 배경 gauge 가
    4 를 보고하는 동안 실제 점유는 5 가 된다.
    """
    from app.db.session import AsyncSessionLocal
    from app.models import EventLog

    async with db_work_session("background", session_factory=AsyncSessionLocal) as db:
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


async def _drain() -> None:
    """큐를 비워 DB 와 stdout 으로 보낸다."""
    # 이 task 의 문맥 전체를 배경으로 분류한다. task 는 요청 문맥을 복사해서
    # 만들어지므로 이 선언이 없으면 기본값인 foreground 로 남는다.
    adopt_role("background")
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
            # 메시지는 예전 그대로 둔다 — 기존 Insights 질의가 이 문자열을 읽는다.
            logger.info("%s", json.dumps(e, ensure_ascii=False), extra=_stdout_fields(e))
        try:
            await _persist(rows)
        except Exception:  # noqa: BLE001 — 기록 실패로 서비스를 세우지 않는다
            logger.warning("event.persist_failed %d건", len(rows), exc_info=True)

    # 종료 중이다. 남은 것을 마저 쓴다.
    if batch:
        with contextlib.suppress(Exception):
            await _persist(batch)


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
