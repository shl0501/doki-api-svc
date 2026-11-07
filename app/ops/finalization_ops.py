"""멈춘 정산을 점검하고 정리하는 운영 명령 (LLD-B B-1).

운영 데이터는 SQL 을 직접 고치지 않고 기존 서비스 함수를 부르는 이 명령으로 바꾼다.

    python -m app.ops.finalization_ops inspect --run-id RUN [--run-id RUN ...]
    python -m app.ops.finalization_ops finalize --run-id RUN --actor NAME --reason TEXT [--apply]
    python -m app.ops.finalization_ops close-without-settlement --run-id RUN --actor NAME --reason TEXT [--apply]
    python -m app.ops.finalization_ops sweep-idle --actor NAME --reason TEXT [--limit N] [--apply]
    python -m app.ops.finalization_ops sweep-stale-calls --actor NAME --reason TEXT [--limit N] [--idle-minutes M] [--apply]

`--apply` 가 없으면 dry-run 이다. 같은 함수를 끝까지 실행하되 커밋을 flush 로 바꾸고 마지막에
롤백한다. 그래서 dry-run 도 바뀔 행과 값을 그대로 보여 준다. chat-svc 에는 읽기(GET)만 보낸다 —
chat-svc 쪽 실행을 닫는 일은 커밋 뒤 정산 워커가 한다.

- `finalize`: 원장에 강제 정산을 요청한다(`request_run(force=True)`, `chat_svc.enqueue_run` 의
  등록된 행 경로와 같다). 정산이 끝나도 통화는 열린 채 남는다 — 자동 정산은 통화를 닫지 않는다.
- `close-without-settlement`: 통화가 열려 있고 사용자 종료가 처리 중이 아니면 `abandon_call` 로
  닫는다. 그 밖(통화가 끝났거나 사용자 종료가 처리 중)에는 원장에 정산 없는 종료와 까닭
  `OPS_CLOSE` 를 남긴다. 까닭이 있으면 정산 워커가 사용자 종료를 기다리는 통화도 결과 없이
  마무리한다. 이미 저장된 정산은 지우지 않는다.

실행할 때마다 `finalization.ops_action` 로그(actor, reason, run_id, 이전·이후 상태)를 남긴다.
"""

from __future__ import annotations

from app.services.character.chat_svc_http import ChatSvcClients
import argparse
import asyncio
import json
import logging
import sys
from contextlib import asynccontextmanager
from datetime import datetime
from uuid import UUID

from sqlalchemy import select

from app.errors import Conflict
from app.models.chatting.call_finalization_intent import CallFinalizationIntent as Intent
from app.models.chatting.chat_run_control_projection import ChatRunControlProjection
from app.models.chatting.chat_run_finalization import ChatRunFinalization as Run
from app.models.chatting.video_chatting import VideoChatting, VideoChattingStatus
from app.services.conversation import finalization as f
from app.services.conversation.finalization_types import ClosedReason

logger = logging.getLogger("app.ops.finalization_ops")

RUN_FIELDS = (
    "run_id", "member_id", "character_id", "stage_uid", "state", "force_finalize",
    "close_without_settlement", "closed_reason", "request_version", "claimed_version",
    "requested_turn_no", "attempt_count", "failure_count", "cap_failure_count",
    "first_failed_at", "available_at",
    "lease_until", "last_error_code", "created_at", "updated_at", "completed_at",
    "lifecycle_operation_id", "lifecycle_command_kind", "lifecycle_dispatched_at",
    "lifecycle_applied_at", "lifecycle_acknowledged_at",
)
INTENT_FIELDS = (
    "call_id", "run_id", "end_reason", "end_requested_at", "completed_at",
    "session_requested_at", "session_last_error_code",
)
CALL_FIELDS = (
    "id", "member_id", "character_id", "status", "started_at", "ended_at",
    "mission_cleared", "billed_minutes", "billed_until",
)
PROJECTION_FIELDS = (
    "status", "admission_closed", "turn_limit", "used_turns", "assessed_through_turn",
    "cutoff_turn", "applied_through_turn", "state_version",
)


class OpsRefused(Conflict):
    """명령이 이 행에 안전하게 적용될 수 없다. 아무것도 바꾸지 않는다.

    HTTP 밖 운영 CLI 의 거절이다. 지금 행 상태와 충돌하므로 뜻은 409 이고, `code` 는
    거절 이유마다 다르다. `detail` 은 사람이 읽는 문장(CLI 출력의 `detail`)이다.
    """

    detail_form = "text"

    def __init__(self, code: str, detail: str) -> None:
        self.code = code
        super().__init__(detail)


class _DryRunSession:
    """커밋을 flush 로 바꾼 세션. 서비스 함수가 스스로 커밋해도 바깥에서 롤백할 수 있다."""

    def __init__(self, session):
        self._session = session

    async def commit(self):
        await self._session.flush()

    def __getattr__(self, name):
        return getattr(self._session, name)


def scope_factory(session_factory, *, apply):
    """세션 하나를 여는 컨텍스트. dry-run 이면 끝에서 롤백한다."""

    @asynccontextmanager
    async def scope():
        session = session_factory()
        try:
            if apply:
                yield session
            else:
                yield _DryRunSession(session)
                await session.rollback()
        finally:
            await session.close()

    return scope


def _plain(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def _fields(obj, names):
    return None if obj is None else {name: _plain(getattr(obj, name)) for name in names}


async def snapshot(db, run_id):
    """원장·통화 의도·통화·실행 상태 사본. 대화 내용과 대사는 싣지 않는다."""
    run = await db.scalar(
        select(Run).where(Run.run_id == run_id).execution_options(populate_existing=True)
    )
    intent = await db.scalar(
        select(Intent).where(Intent.run_id == run_id).execution_options(populate_existing=True)
    )
    call = None
    if intent is not None:
        call = await db.scalar(
            select(VideoChatting).where(VideoChatting.id == intent.call_id)
            .execution_options(populate_existing=True)
        )
    projection = await db.get(ChatRunControlProjection, run_id)
    run_view = _fields(run, RUN_FIELDS)
    if run is not None and run.settlement:
        settled = run.settlement
        run_view["settlement"] = {
            key: settled.get(key)
            for key in ("passed", "affinity_score", "affinity_target", "reason_codes", "applied_stage")
        }
    return {
        "run": run_view,
        "intent": _fields(intent, INTENT_FIELDS),
        "call": _fields(call, CALL_FIELDS),
        "control_projection": _fields(projection, PROJECTION_FIELDS),
    }


async def remote_summary(chat: ChatSvcClients, member_id, run_id):
    """chat-svc `GET /v1/runs/{id}` 요약. 대화와 대사는 싣지 않는다."""
    from app.services.character import chat_svc

    try:
        body = await chat_svc._run_body(chat, member_id, run_id)
    except Exception as exc:  # noqa: BLE001
        return {"readable": False, "error_type": type(exc).__name__}
    if not isinstance(body, dict):
        return {"readable": False}
    chapter = body.get("chapter") if isinstance(body.get("chapter"), dict) else {}
    turn = body.get("turn") if isinstance(body.get("turn"), dict) else {}
    settlement = body.get("settlement") if isinstance(body.get("settlement"), dict) else None
    assessment = body.get("assessment") if isinstance(body.get("assessment"), dict) else None
    return {
        "readable": True,
        "run_id": body.get("runId"),
        "status": chapter.get("status"),
        "turn_limit": chapter.get("turnLimit"),
        "turns_used": turn.get("used"),
        "turns_remaining": turn.get("remaining"),
        "settlement_outcome": settlement.get("outcome") if settlement else None,
        # chat-svc 가 아직 내지 않으면 None 이다(LLD-B 4.2).
        "assessment_blocked": assessment.get("blocked") if assessment else None,
        "assessment_blocked_since": assessment.get("blockedSince") if assessment else None,
        # 종단 제안이 있으면 chat-svc 가 /abandon 을 거절한다("terminal resolution has started").
        "final_proposal_present": "userFinalMessage" in body,
    }


async def _member_of(session_factory, run_id):
    async with session_factory() as db:
        row = await db.get(Run, run_id)
        return None if row is None else row.member_id


async def _locked_snapshot(db, run_id):
    """쌍 잠금을 먼저 잡고 읽는다. 결정은 잠긴 상태를 보고 내린다."""
    await f.begin_write(db)
    row = await db.get(Run, run_id)
    if row is None:
        raise OpsRefused("RUN_NOT_REGISTERED", "원장 행이 없습니다.")
    await f.lock_pair(db, row.member_id, row.character_id)
    return await snapshot(db, run_id)


async def inspect(chat: ChatSvcClients, session_factory, run_ids):
    reports = []
    for run_id in run_ids:
        async with session_factory() as db:
            local = await snapshot(db, run_id)
            await db.rollback()
        member_id = local["run"]["member_id"] if local["run"] else None
        remote = await remote_summary(chat, member_id, run_id) if member_id is not None else None
        reports.append({"run_id": run_id, "local": local, "remote": remote})
    return {"command": "inspect", "runs": reports}


def _log_action(command, *, actor, reason, run_id, applied, before, after):
    logger.warning(
        "finalization.ops_action command=%s actor=%s reason=%s run_id=%s applied=%s before=%s after=%s",
        command, actor, reason, run_id, applied,
        json.dumps(before, ensure_ascii=False, default=str, sort_keys=True),
        json.dumps(after, ensure_ascii=False, default=str, sort_keys=True),
    )


def _state(view):
    run, call, intent = view["run"] or {}, view["call"] or {}, view["intent"] or {}
    return {
        "run_state": run.get("state"),
        "force_finalize": run.get("force_finalize"),
        "close_without_settlement": run.get("close_without_settlement"),
        "closed_reason": run.get("closed_reason"),
        "call_status": call.get("status"),
        "end_reason": intent.get("end_reason"),
    }


async def finalize(session_factory, *, run_id, actor, reason, apply):
    scope = scope_factory(session_factory, apply=apply)
    async with scope() as db:
        before = await _locked_snapshot(db, run_id)
        await f.request_run(db, run_id=run_id, force=True)
        after = await snapshot(db, run_id)
        await db.commit()
    notes = []
    if after["run"]["state"] == before["run"]["state"] and after["run"]["request_version"] == before["run"]["request_version"]:
        notes.append("변화 없음: 이미 정산됐거나, 정산 없는 종료 중이거나, 강제 정산이 이미 요청돼 있습니다.")
    if (after["call"] or {}).get("status") == VideoChattingStatus.ACTIVE:
        notes.append("정산이 끝나도 통화는 열린 채 남습니다. close-without-settlement 가 통화만 닫고 정산은 남깁니다.")
    _log_action("finalize", actor=actor, reason=reason, run_id=run_id, applied=apply,
                before=_state(before), after=_state(after))
    return {"command": "finalize", "run_id": run_id, "applied": apply,
            "before": before, "after": after, "notes": notes}


async def close_without_settlement(chat: ChatSvcClients, session_factory, *, run_id, actor, reason, apply):
    from app.services.conversation.service import abandon_call

    member_id = await _member_of(session_factory, run_id)
    if member_id is None:
        raise OpsRefused("RUN_NOT_REGISTERED", "원장 행이 없습니다.")
    # 원격 읽기는 트랜잭션 밖에서 한다.
    remote = await remote_summary(chat, member_id, run_id)
    notes = []
    if remote.get("final_proposal_present"):
        notes.append(
            "chat-svc 실행에 종단 제안이 있어 /abandon 이 거절됩니다. 정산 워커가 CLOSE_UNAVAILABLE 로 "
            "재시도하게 되므로 chat-svc 쪽 정리가 먼저 필요합니다."
        )
    scope = scope_factory(session_factory, apply=apply)
    async with scope() as db:
        before = await _locked_snapshot(db, run_id)
        run = before["run"]
        if run["lifecycle_command_kind"] == "FINALIZE" and run["lifecycle_applied_at"] is None:
            # 수명 주기 명령은 실행마다 operation id 가 하나로 고정돼 있다. 이미 준비된 FINALIZE 는
            # 정산 없는 종료로 바꿔 보낼 수 없고, 워커는 같은 FINALIZE 를 다시 보낸다.
            raise OpsRefused(
                "LIFECYCLE_FINALIZE_PENDING",
                "이미 FINALIZE 수명 주기 명령이 준비·발송된 실행입니다. chat-svc 쪽에서 그 명령을 끝내야 합니다.",
            )
        call, intent = before["call"], before["intent"]
        end_in_progress = bool(
            intent and intent["end_requested_at"] is not None and intent["completed_at"] is None
        )
        if call and call["status"] == VideoChattingStatus.ACTIVE and not end_in_progress:
            path = "abandon_call"
            await abandon_call(db, member_id=run["member_id"], call_id=call["id"])  # commits
            await f.lock_pair(db, run["member_id"], run["character_id"])
            row = await f._run(db, run_id)
            if row.state != "succeeded" and row.close_without_settlement and row.closed_reason is None:
                row.closed_reason = ClosedReason.OPS_CLOSE.value
                await db.flush()
        else:
            path = "ledger"
            await f.request_unjudged_close(db, run_id=run_id, reason=ClosedReason.OPS_CLOSE)
        after = await snapshot(db, run_id)
        await db.commit()
    if before["run"]["state"] == "succeeded":
        notes.append("이미 정산된 실행입니다. 저장된 정산은 그대로 두고 통화만 닫습니다.")
    _log_action("close-without-settlement", actor=actor, reason=reason, run_id=run_id,
                applied=apply, before=_state(before), after=_state(after))
    return {"command": "close-without-settlement", "run_id": run_id, "applied": apply,
            "path": path, "remote": remote, "before": before, "after": after, "notes": notes}


async def sweep_idle(chat: ChatSvcClients, session_factory, *, actor, reason, apply, limit):
    from app.services.conversation.finalization_idle_sweep import sweep_idle as run_sweep

    results = await run_sweep(
        chat,
        session_factory, limit=limit, open_session=scope_factory(session_factory, apply=apply)
    )
    rows = [{**_plain_result(item)} for item in results]
    logger.warning(
        "finalization.ops_action command=sweep-idle actor=%s reason=%s applied=%s count=%s",
        actor, reason, apply, len(rows),
    )
    return {"command": "sweep-idle", "applied": apply, "results": rows}


async def sweep_stale_calls(chat: ChatSvcClients, session_factory, *, actor, reason, apply, limit, idle_minutes):
    from app.services.conversation.stale_call_sweep import sweep_stale_calls as run_sweep

    results = await run_sweep(
        chat,
        session_factory, limit=limit, idle_minutes=idle_minutes,
        open_session=scope_factory(session_factory, apply=apply),
    )
    rows = [_plain_result(item) for item in results]
    logger.warning(
        "finalization.ops_action command=sweep-stale-calls actor=%s reason=%s applied=%s count=%s",
        actor, reason, apply, len(rows),
    )
    return {"command": "sweep-stale-calls", "applied": apply, "results": rows}


def _plain_result(item):
    return {name: _plain(getattr(item, name)) for name in item.__slots__}


def build_parser():
    parser = argparse.ArgumentParser(prog="python -m app.ops.finalization_ops")
    commands = parser.add_subparsers(dest="command", required=True)
    inspect_cmd = commands.add_parser("inspect")
    inspect_cmd.add_argument("--run-id", action="append", required=True)
    for name in ("finalize", "close-without-settlement"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--run-id", required=True)
        cmd.add_argument("--actor", required=True)
        cmd.add_argument("--reason", required=True)
        cmd.add_argument("--apply", action="store_true")
    idle = commands.add_parser("sweep-idle")
    stale = commands.add_parser("sweep-stale-calls")
    for cmd in (idle, stale):
        cmd.add_argument("--actor", required=True)
        cmd.add_argument("--reason", required=True)
        cmd.add_argument("--apply", action="store_true")
    idle.add_argument("--limit", type=int, default=50)
    stale.add_argument("--limit", type=int, default=200)
    stale.add_argument("--idle-minutes", type=int, default=None)
    return parser


async def execute(chat: ChatSvcClients, args, session_factory):
    if args.command == "inspect":
        return await inspect(chat, session_factory, args.run_id)
    if args.command == "finalize":
        return await finalize(session_factory, run_id=args.run_id, actor=args.actor,
                              reason=args.reason, apply=args.apply)
    if args.command == "close-without-settlement":
        return await close_without_settlement(chat, session_factory, run_id=args.run_id, actor=args.actor,
                                              reason=args.reason, apply=args.apply)
    if args.command == "sweep-idle":
        return await sweep_idle(chat, session_factory, actor=args.actor, reason=args.reason,
                                apply=args.apply, limit=args.limit)
    return await sweep_stale_calls(chat, session_factory, actor=args.actor, reason=args.reason,
                                   apply=args.apply, limit=args.limit, idle_minutes=args.idle_minutes)


async def _main(argv):
    from app.clients import open_clients
    from app.config import get_settings
    from app.db.session import AsyncSessionLocal, engine
    from app.logging_config import configure_logging

    args = build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings.debug)
    # 진입점이 외부 클라이언트를 만들어 넘긴다(ADR-0035 X3). 운영 CLI 는 대화 스트림을 받지 않는다.
    async with open_clients(settings, chat_stream=False) as clients:
        try:
            result, code = await execute(clients.chat, args, AsyncSessionLocal), 0
        except OpsRefused as exc:
            result, code = {"command": args.command, "refused": exc.code, "detail": exc.detail}, 2
        finally:
            await engine.dispose()
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return code


def main(argv=None):
    return asyncio.run(_main(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":
    sys.exit(main())
