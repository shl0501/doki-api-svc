"""오래 idle 로 남은 정산 원장을 chat-svc 상태로 다시 확인한다 (LLD-B B-5).

정산 원장은 진행 확인(`finish_check`)이 "아직 진행 중"이라고 판단하면 `idle` 로 쉰다.
그 판단 뒤에 회원이 떠나 다음 요청이 오지 않으면, 턴을 다 쓴 실행도 다시 확인되지 않은 채
남는다. 이 점검은 그런 행을 chat-svc 의 실제 상태로 다시 깨운다.

    RESOLVING (또는 턴 소진)  → 강제 정산 요청(request_run force=True)
    COMPLETED · ABANDONED      → 기존 정리 경로(정산 없는 종료 요청; 정산이 있으면 반영)
    ACTIVE                     → updated_at 만 갱신해 다음 점검까지 미룬다
    읽기 실패·모양 불일치       → 건너뛴다

원격 조회 동안에는 잠금이나 트랜잭션을 들고 있지 않는다. 후보는 짧은 읽기로 고르고,
행동하기 직전에 쌍 잠금 아래에서 그 행이 그대로인지 다시 확인한다. 여러 제어 프로세스가
같이 돌아도 겹친 요청은 `request_run` 이 한 번으로 합친다.
"""

from __future__ import annotations

from app.services.character.chat_svc_http import ChatSvcClients
import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select

from app.config import get_settings
from app.models.chatting.chat_run_finalization import ChatRunFinalization as Run
from app.services.conversation import finalization as f

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 50


@dataclass(frozen=True, slots=True)
class IdleRescue:
    run_id: str
    member_id: int
    character_id: int
    #: chat-svc 의 `chapter.status`. 읽지 못했으면 None.
    remote_status: str | None
    #: finalize · reconcile · touch · skip_unreadable · skip_changed · skip_unknown
    action: str


def _default_open_session(session_factory):
    from app.services.common.db_work_budget import db_work_session

    return lambda: db_work_session(session_factory=session_factory)


def remote_state(body, *, run_id):
    """(status, exhausted). 모양이 어긋나면 (None, False) — 모른다."""
    if not isinstance(body, dict) or body.get("runId") != run_id:
        return None, False
    chapter, turn = body.get("chapter"), body.get("turn")
    if not isinstance(chapter, dict) or not isinstance(turn, dict):
        return None, False
    status = chapter.get("status")
    if status not in {"ACTIVE", "RESOLVING", "COMPLETED", "ABANDONED"}:
        return None, False
    remaining = turn.get("remaining")
    exhausted = status == "RESOLVING" or (
        status == "ACTIVE" and type(remaining) is int and remaining == 0
    )
    return status, exhausted


async def idle_candidates(db, *, now, age_seconds, limit):
    cutoff = now - timedelta(seconds=age_seconds)
    rows = await db.execute(
        select(Run.run_id, Run.member_id, Run.character_id, Run.updated_at)
        .where(
            Run.state == "idle",
            Run.completed_at.is_(None),
            Run.close_without_settlement.is_(False),
            Run.updated_at < cutoff,
        )
        .order_by(Run.updated_at, Run.run_id)
        .limit(limit)
    )
    return [tuple(row) for row in rows]


async def sweep_idle(chat: ChatSvcClients, session_factory, *, now=None, limit=DEFAULT_LIMIT, age_seconds=None, open_session=None):
    """한 번 훑는다. 행마다 무엇을 했는지 돌려준다."""
    from app.services.character import chat_svc

    settings = get_settings()
    age = settings.finalization_idle_sweep_age_seconds if age_seconds is None else age_seconds
    open_session = open_session or _default_open_session(session_factory)
    async with open_session() as db:
        db_now = await f.database_now(db, now)
        candidates = await idle_candidates(db, now=db_now, age_seconds=age, limit=limit)
        await db.commit()
    results = []
    for run_id, member_id, character_id, seen_updated_at in candidates:
        try:
            body = await chat_svc._run_body(chat, member_id, run_id)
        except Exception as exc:  # noqa: BLE001 — 한 행의 읽기 실패가 나머지를 막지 않는다.
            logger.warning("finalization.idle_read_failed run_id=%s error_type=%s", run_id, type(exc).__name__)
            body = None
        status, exhausted = remote_state(body, run_id=run_id)
        if status is None:
            results.append(IdleRescue(run_id, member_id, character_id, None, "skip_unreadable"))
            continue
        async with open_session() as db:
            await f.lock_pair(db, member_id, character_id)
            row = await f._run(db, run_id)
            if (
                row is None
                or row.state != "idle"
                or row.close_without_settlement
                or row.completed_at is not None
                or f._utc(row.updated_at) != f._utc(seen_updated_at)
            ):
                action = "skip_changed"
            elif exhausted:
                await f.request_run(db, run_id=run_id, force=True)
                action = "finalize"
            elif status in ("COMPLETED", "ABANDONED"):
                # 정산 없는 종료 요청은 워커의 종료 경로를 탄다. 그 경로는 정산이 있으면 먼저
                # 반영하고(_apply), 없으면 판정 없이 정리한다(_retire_unjudged).
                await f.request_exact_run_cleanup(db, run_id=run_id)
                action = "reconcile"
            elif status == "ACTIVE":
                row.updated_at = await f.database_now(db)
                await db.flush()
                action = "touch"
            else:
                action = "skip_unknown"
            await db.commit()
        if action in ("finalize", "reconcile"):
            logger.info(
                "finalization.idle_rescued run_id=%s status=%s action=%s", run_id, status, action
            )
        results.append(IdleRescue(run_id, member_id, character_id, status, action))
    return results


async def run_idle_sweeps(chat: ChatSvcClients, session_factory, *, interval_seconds):
    """제어 프로세스의 주기 작업. 실패는 다음 주기로 넘긴다."""
    while True:
        try:
            await sweep_idle(chat, session_factory)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("finalization.idle_sweep_failed error_type=%s", type(exc).__name__)
        await asyncio.sleep(interval_seconds)
