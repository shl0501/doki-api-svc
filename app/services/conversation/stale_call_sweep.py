"""활동 없이 열려 있는 통화를 닫는다 (LLD-B B-6).

회원이 통화 화면을 떠나도 종료 요청이 오지 않으면 통화가 `active` 로 남는다. 이 작업은
시작 시각, `billed_until`, 그 통화의 마지막 턴 갱신 시각 중 가장 늦은 값이 정해진 시간보다
오래된 통화를 닫는다.

    턴을 다 쓴 실행(RESOLVING)       → 강제 정산 요청. 통화는 다음 점검이 닫는다
    그 밖(진행 중·끝난 실행·실행 없음) → `abandon_call` 로 판정 없이 닫는다
    사용자 종료가 처리 중인 통화       → 건너뛴다(정산 워커가 맡는다)
    chat-svc 를 읽지 못함             → 건너뛴다

`abandon_call` 은 통화 상태·종료 시각·종료 표지와 실행 정리 요청만 쓴다. 과금 칸
(`billed_minutes`·`billed_until`)은 다시 계산하지 않으므로 이 작업도 그 값을 바꾸지 않는다.
행동 직전에는 쌍 잠금 아래에서 통화가 아직 오래됐는지 다시 확인한다. 새 턴의 접수도 같은
쌍 잠금을 잡으므로, 확인과 종료 사이에 들어온 턴과 겹치지 않는다.
"""

from __future__ import annotations

from app.services.character.chat_svc_http import ChatSvcClients
import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select

from app.config import get_settings
from app.models.chatting.call_finalization_intent import CallFinalizationIntent as Intent
from app.models.chatting.chat_run_finalization import ChatRunFinalization as Run
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.video_chatting import VideoChatting, VideoChattingStatus
from app.services.conversation import finalization as f
from app.services.conversation.finalization_idle_sweep import remote_state

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 200


@dataclass(frozen=True, slots=True)
class StaleCallResult:
    call_id: int
    member_id: int
    character_id: int
    run_id: str | None
    remote_status: str | None
    #: finalize · abandon · skip_active · skip_end_in_progress · skip_unreadable
    action: str
    billed_minutes: int
    billed_until: datetime | None


def _default_open_session(session_factory):
    from app.services.common.db_work_budget import db_work_session

    return lambda: db_work_session(session_factory=session_factory)


async def stale_call_candidates(db, *, cutoff, limit):
    recent_turn = (
        select(ChatStreamTurn.id)
        .where(
            ChatStreamTurn.video_chatting_id == VideoChatting.id,
            ChatStreamTurn.updated_at >= cutoff,
        )
        .exists()
    )
    rows = await db.execute(
        select(VideoChatting.id, VideoChatting.member_id, VideoChatting.character_id)
        .where(
            VideoChatting.status == VideoChattingStatus.ACTIVE,
            VideoChatting.started_at < cutoff,
            (VideoChatting.billed_until.is_(None)) | (VideoChatting.billed_until < cutoff),
            ~recent_turn,
        )
        .order_by(VideoChatting.started_at, VideoChatting.id)
        .limit(limit)
    )
    return [tuple(row) for row in rows]


async def last_activity(db, call):
    """시작 시각, billed_until, 마지막 턴 갱신 시각 중 가장 늦은 값."""
    last_turn = await db.scalar(
        select(func.max(ChatStreamTurn.updated_at)).where(
            ChatStreamTurn.video_chatting_id == call.id
        )
    )
    values = [value for value in (call.started_at, call.billed_until, last_turn) if value is not None]
    return max(f._utc(value) for value in values) if values else None


async def _locked_stale_call(db, *, call_id, member_id, character_id, cutoff):
    """쌍 잠금 아래에서 통화가 아직 열려 있고 오래됐는지, 종료가 처리 중은 아닌지 본다."""
    await f.begin_write(db)
    await f.lock_pair(db, member_id, character_id)
    call = await f._call(db, call_id)
    if call is None or call.status != VideoChattingStatus.ACTIVE:
        return None, None, "skip_active"
    activity = await last_activity(db, call)
    if activity is None or activity >= cutoff:
        return call, None, "skip_active"
    intent = await db.get(Intent, call_id)
    if intent is not None and intent.end_requested_at is not None and intent.completed_at is None:
        return call, intent, "skip_end_in_progress"
    return call, intent, None


async def sweep_stale_calls(chat: ChatSvcClients, session_factory, *, now=None, idle_minutes=None, limit=DEFAULT_LIMIT, open_session=None):
    """한 번 훑는다. 통화마다 무엇을 했는지 돌려준다."""
    from app.services.character import chat_svc
    from app.services.conversation.service import abandon_call

    settings = get_settings()
    minutes = settings.stale_call_idle_minutes if idle_minutes is None else idle_minutes
    open_session = open_session or _default_open_session(session_factory)
    async with open_session() as db:
        cutoff = await f.database_now(db, now) - timedelta(minutes=minutes)
        candidates = await stale_call_candidates(db, cutoff=cutoff, limit=limit)
        await db.commit()
    results = []
    for call_id, member_id, character_id in candidates:
        run_id = remote_status = None
        needs_remote = False
        async with open_session() as db:
            call, intent, skip = await _locked_stale_call(
                db, call_id=call_id, member_id=member_id, character_id=character_id, cutoff=cutoff
            )
            run_id = intent.run_id if intent is not None else None
            if skip is None and run_id is not None:
                run = await db.get(Run, run_id)
                needs_remote = (
                    run is not None and run.state != "succeeded" and not run.close_without_settlement
                )
            billed = (call.billed_minutes, call.billed_until) if call is not None else (0, None)
            await db.commit()
        if skip is not None:
            results.append(StaleCallResult(call_id, member_id, character_id, run_id, None, skip, *billed))
            continue
        exhausted = False
        if needs_remote:
            # 원격 조회 동안에는 잠금을 들고 있지 않는다.
            try:
                body = await chat_svc._run_body(chat, member_id, run_id)
            except Exception as exc:  # noqa: BLE001
                logger.warning("stale_call.read_failed call_id=%s error_type=%s", call_id, type(exc).__name__)
                body = None
            remote_status, exhausted = remote_state(body, run_id=run_id)
            if remote_status is None:
                results.append(StaleCallResult(call_id, member_id, character_id, run_id, None, "skip_unreadable", *billed))
                continue
        async with open_session() as db:
            call, intent, skip = await _locked_stale_call(
                db, call_id=call_id, member_id=member_id, character_id=character_id, cutoff=cutoff
            )
            if skip is not None:
                action = skip
                await db.commit()
            elif exhausted:
                # 10턴을 채운 실행은 정상 정산을 먼저 시도한다. 통화는 열어 둔다 — 정산이
                # 끝나면 다음 점검이 abandon_call 로 닫고, 저장된 정산은 그대로 남는다.
                await f.request_run(db, run_id=run_id, force=True)
                action = "finalize"
                await db.commit()
            else:
                await abandon_call(db, member_id=member_id, call_id=call_id)  # commits
                action = "abandon"
            if call is not None:
                billed = (call.billed_minutes, call.billed_until)
        if action in ("finalize", "abandon"):
            logger.info(
                "stale_call.closed call_id=%s run_id=%s status=%s action=%s",
                call_id, run_id, remote_status, action,
            )
        results.append(StaleCallResult(call_id, member_id, character_id, run_id, remote_status, action, *billed))
    return results


async def run_stale_call_sweeps(chat: ChatSvcClients, session_factory, *, interval_seconds):
    """제어 프로세스의 주기 작업. 실패는 다음 주기로 넘긴다."""
    while True:
        try:
            await sweep_stale_calls(chat, session_factory)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("stale_call.sweep_failed error_type=%s", type(exc).__name__)
        await asyncio.sleep(interval_seconds)
