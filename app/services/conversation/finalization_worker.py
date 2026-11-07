"""A bounded durable runner owns execution; HTTP waiters only observe it."""

from __future__ import annotations

from app.services.character.chat_svc_http import ChatSvcClients
import asyncio
import logging
import time
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import wraps

from sqlalchemy import literal, select

from app.models.member.content_locale import DEFAULT_CONTENT_LOCALE
from app.services.common import worker_timing as timing
from app.config import get_settings
from app.services.common.capacity import CapacityExceeded, capacity_scope
from app.services.common import command_stages
from app.services.common import session_cleanup
from app.models.chatting.chat_run_finalization import ChatRunFinalization
from app.models.chatting.video_chatting import VideoChatting, VideoChattingStatus
from app.services.character import chat_svc
from app.services.character.run_open import LocaleNotAvailable
from app.services.conversation import finalization as f
from app.services.conversation.errors import CallNotFound, ObserverCapacityExceeded
from app.services.conversation.finalization_types import AttemptOutcome
from app.services.conversation.lifecycle_types import LifecyclePurpose
from app.services.common.db_work_budget import adopt_role

logger = logging.getLogger(__name__)

# One polling SELECT per chunk of observed runs. Observer count is unbounded now,
# so a single IN (...) list would grow the SQL parameters and plan cost with it.
_OBSERVE_CHUNK = 200


@dataclass(frozen=True, slots=True)
class ObserverEvent:
    purpose: LifecyclePurpose
    active: int
    waiting: int
    wait_ms: float
    outcome: str
    reason: str | None


@dataclass(frozen=True, slots=True)
class LifecycleExecutionEvent:
    purpose: LifecyclePurpose
    active: int
    waiting: int
    due_age_ms: float
    claim_wait_ms: float
    execution_ms: float
    outcome: str
    reason: str | None


@dataclass(frozen=True, slots=True)
class CompletionExecutionEvent:
    purpose: LifecyclePurpose
    active: int
    waiting: int
    acquire_wait_ms: float
    claim_ms: float
    execution_ms: float
    outcome: str
    reason: str | None


lifecycle_events: deque[LifecycleExecutionEvent] = deque(maxlen=512)
completion_events: deque[CompletionExecutionEvent] = deque(maxlen=512)


class InFlight:
    """A gauge of work in progress. It counts; it never blocks.

    Dispatch and completion are bounded by the fixed number of consumer tasks
    the runner starts, so there is no queue in front of them and `waiting` is
    always zero. Keeping the count lets the execution events go on reporting how
    many consumers were busy, which is what those records were read for.
    """

    __slots__ = ("active", "waiting")

    def __init__(self):
        self.active = 0
        self.waiting = 0

    @asynccontextmanager
    async def running(self):
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1


dispatch_in_flight = InFlight()
completion_in_flight = InFlight()


def now():
    return datetime.now(timezone.utc)


def _drain_database_call(operation):
    @wraps(operation)
    async def wrapped(*args, **kwargs):
        # Finish the short DB operation before delivering caller cancellation.
        # Driver-level cursor cancellation can otherwise outlive rollback/close.
        async def bounded():
            async with asyncio.timeout(get_settings().call_finalization_db_timeout_seconds):
                return await operation(*args, **kwargs)

        task = asyncio.create_task(bounded())
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
            except Exception:
                break  # Retrieve the result below, preserving caller cancellation.
        try:
            return task.result()
        finally:
            if cancelled:
                raise asyncio.CancelledError
    return wrapped


class _SessionOperations:
    _io_methods = frozenset({"execute", "scalar", "scalars", "get", "flush", "commit", "rollback", "refresh"})

    def __init__(self, session):
        self._session = session

    def __getattr__(self, name):
        operation = getattr(self._session, name)
        return _drain_database_call(operation) if name in self._io_methods else operation


async def _close_session(db, interrupted):
    # The runner propagates a recovered close failure: a broken cleanup must not
    # reach the polling loop looking like an ordinary retryable error. A failed
    # or timed-out rollback must not return an uncertain connection either; the
    # asyncpg adapter terminates invalidated connections after at most its 2s
    # graceful-close allowance, including on cancellation.
    await session_cleanup.close_session(
        db,
        interrupted=interrupted,
        timeout=get_settings().db_cleanup_timeout_seconds,
        propagate_failure=True,
    )


@asynccontextmanager
async def _session(session_factory, *, role=None):
    # AsyncSession.__aexit__ shields close but can return cancellation before the
    # spawned close completes. Own and drain that cleanup task explicitly so
    # a stopped runner/waiter cannot leave a checkout behind.
    from app.services.common.db_work_budget import current_role, db_work_slot

    # A background permit is taken before the session exists and returned only
    # after the drain below finishes, so a cancelled body never leaves a checkout
    # behind a freed permit. Callers on a request path pass role="foreground" and
    # take no permit at all.
    #
    # db_pool_wait spans this whole acquisition, from asking for a session until a
    # physical connection is in hand, so it means the same thing on both paths.
    # mark_permit() only fires where a permit actually exists.
    effective = role or current_role()
    async with command_stages.db_session(role=effective):
        async with db_work_slot(effective):
            if effective == "background":
                command_stages.mark_permit()
            async with _drained_session(session_factory) as operations:
                yield operations


@asynccontextmanager
async def _drained_session(session_factory):
    db = session_factory()
    interrupted = False
    body_cancelled = False
    try:
        # Bound the whole transaction as well as each individual DB command.
        # Repeated short commands must not evade the lease's DB allowance.
        async with asyncio.timeout(get_settings().call_finalization_db_timeout_seconds):
            yield _SessionOperations(db)
    except asyncio.CancelledError:
        body_cancelled = interrupted = True
        raise
    except TimeoutError:
        interrupted = True
        raise
    finally:
        # A cancelled driver read may retain an unfinished cursor even after
        # rollback (notably SQLite). Discard its physical connection rather than
        # return that uncertain connection to the pool.
        # Cleanup failure must never turn a canceled runner into an ordinary
        # retryable failure that its polling loop would swallow and continue.
        await session_cleanup.drain(
            _close_session(db, interrupted),
            cancelled=body_cancelled,
            on_error=lambda exc: logger.warning(
                "finalization.cleanup_failed error_type=%s", type(exc).__name__
            ),
        )


async def _run_unavailable(chat: ChatSvcClients, session_factory, claim, *, retry_code="RUN_UNAVAILABLE"):
    """RUN_UNAVAILABLE 자리에서 부른다. chat-svc 가 구조화된 RUN_NOT_FOUND 404 로 확답할 때만
    소실 관찰을 쌓고, 그 밖의 실패는 지금까지처럼 재시도한다. 연속·기간 조건을 채우면
    작업을 RUN_GONE 으로 은퇴시키고 통화를 닫는다(정산 없음, 행은 보존)."""
    if not await chat_svc.run_is_gone(chat, claim.identity.member_id, claim.identity.run_id):
        return await _retry(session_factory, claim, retry_code)
    async with _session(session_factory) as db:
        await f.begin_write(db)
        outcome = await f.record_run_gone(db, claim=claim, now=now())
        await db.commit()
    if outcome == AttemptOutcome.RUN_GONE:
        logger.error(
            "finalization.run_gone run_id=%s member_id=%s character_id=%s",
            claim.identity.run_id, claim.identity.member_id, claim.identity.character_id,
        )
    return outcome


async def _retry(session_factory, claim, code, *, next_due=None):
    async with _session(session_factory) as db:
        await f.begin_write(db)
        result = await f.record_retry(db, claim=claim, error_code=code, now=now(), next_due=next_due)
        await db.commit()
        logger.info(
            "finalization.retry run_id=%s attempt=%s failure_count=%s code=%s delay_seconds=%s outcome=%s",
            claim.identity.run_id,
            claim.attempt_count,
            claim.failure_count + int(code != "GENERATION_PENDING"),
            code,
            f.retry_delay_seconds(error_code=code, failure_count=claim.failure_count + 1),
            result,
        )
        return result


async def _read_run(chat: ChatSvcClients, session_factory, claim):
    body = await chat_svc._run_body(
        chat,
        claim.identity.member_id,
        claim.identity.run_id,
        # 정산 판정을 기다리는 재조회라 조회용보다 긴 시한의 클라이언트로 읽는다.
        rest=chat.turn,
    )
    if not isinstance(body, dict):
        return None
    if body.get("runId") != claim.identity.run_id or body.get("chapterUid") != str(
        claim.identity.stage_uid
    ):
        return None
    chapter, turn = body.get("chapter"), body.get("turn")
    if not isinstance(chapter, dict) or not isinstance(turn, dict):
        return None
    if chapter.get("status") not in {"ACTIVE", "RESOLVING", "COMPLETED", "ABANDONED"}:
        return None
    if "turnLimit" not in chapter or "remaining" not in turn:
        return None
    limit, used, remaining = chapter["turnLimit"], turn.get("used"), turn["remaining"]
    if type(used) is not int or used < 0:
        return None
    if limit is None:
        if remaining is not None:
            return None
    elif (
        type(limit) is not int
        or limit <= 0
        or type(remaining) is not int
        or not 0 <= remaining <= limit
    ):
        return None
    from app.models.character.character import Character

    async with _session(session_factory) as db:
        character_uid = await db.scalar(
            select(Character.character_uid).where(
                Character.id == claim.identity.character_id
            )
        )
        if character_uid is None or body.get("characterUid") != str(character_uid):
            return None
        await f.clear_run_gone_streak(db, claim=claim, now=now())
        await db.commit()
    return body


async def _apply(chat: ChatSvcClients, session_factory, claim, remote):
    if (
        remote.run_id != claim.identity.run_id
        or remote.stage_uid != claim.identity.stage_uid
        or type(remote.passed) is not bool
    ):
        return await _retry(session_factory, claim, "SETTLEMENT_IDENTITY_CONFLICT")
    if not await _begin_closed_reconciliation(session_factory, claim, judged=True):
        return AttemptOutcome.LEASE_LOST
    # A validated settlement confirms remote closure. Retire missing admissions
    # and materialize all committed terminals before completing the durable job.
    sweep = await _completed_turns_available(chat, session_factory, claim, confirmed_closed=True)
    if sweep.unfinished:
        return await _retry(session_factory, claim, "GENERATION_PENDING", next_due=sweep.next_due)
    async with _session(session_factory) as db:
        await f.begin_write(db)
        outcome = await f.ingest_settlement(db, claim=claim, remote=remote, now=now())
        await db.commit()
        return outcome


async def _retire_unjudged(chat: ChatSvcClients, session_factory, claim, *, body):
    if not await _begin_closed_reconciliation(session_factory, claim, judged=False):
        return AttemptOutcome.LEASE_LOST
    sweep = await _completed_turns_available(chat, session_factory, claim, confirmed_closed=True)
    if sweep.unfinished:
        return await _retry(session_factory, claim, "GENERATION_PENDING", next_due=sweep.next_due)
    from app.services.conversation.run_state_projection import ConfirmedClosure
    # body 는 `_terminal_without_judgment` 를 통과한 REST 스냅샷이다 — 확인된 종료로 넘긴다.
    closure = ConfirmedClosure(body["chapter"]["status"], body["turn"]["used"])
    async with _session(session_factory) as db:
        await f.begin_write(db)
        outcome = await f.finish_abandoned(db, claim=claim, now=now(), free_chat=body["chapter"]["turnLimit"] is None and body["chapter"]["status"] == "COMPLETED", closure=closure)
        await db.commit()
        return outcome


async def _begin_closed_reconciliation(session_factory, claim, *, judged):
    async with _session(session_factory) as db:
        result = await f.begin_closed_reconciliation(db, claim=claim, now=now(), judged=judged)
        await db.commit()
        return result


def _terminal_without_judgment(body):
    """Only validated ABANDONED or completed FREE_CHAT may retire unjudged."""
    chapter = body["chapter"]
    return chapter["status"] == "ABANDONED" or (
        chapter["status"] == "COMPLETED" and chapter["turnLimit"] is None
    )


def _assessment_blocked(body):
    """chat-svc 가 이 RESOLVING 실행을 평가 불가로 확답했는가.

    `assessment.blocked` 는 chat-svc 가 새로 내는 필드다. 필드가 없거나 모양이 다르면
    모른다로 읽고 예전처럼 재시도한다. 참(True)만 믿는다.
    """
    if not get_settings().finalization_blocked_close_enabled:
        return False
    if body["chapter"]["status"] != "RESOLVING":
        return False
    assessment = body.get("assessment")
    return isinstance(assessment, dict) and assessment.get("blocked") is True


async def _close_blocked(session_factory, claim, body):
    from app.services.conversation.finalization_types import ClosedReason

    async with _session(session_factory) as db:
        await f.begin_write(db)
        outcome = await f.mark_unjudged_close(
            db, claim=claim, reason=ClosedReason.ASSESSMENT_BLOCKED, now=now()
        )
        await db.commit()
    if outcome == AttemptOutcome.BLOCKED_CLOSE:
        assessment = body.get("assessment") or {}
        logger.warning(
            "finalization.assessment_blocked_close run_id=%s member_id=%s character_id=%s blocked_since=%s",
            claim.identity.run_id, claim.identity.member_id, claim.identity.character_id,
            assessment.get("blockedSince"),
        )
    return outcome


async def _completed_turns_available(chat: ChatSvcClients, session_factory, claim, *, confirmed_closed=False):
    if get_settings().chat_event_driven_recovery_enabled and confirmed_closed:
        from app.services.chat_stream.reconcile_schedule import SweepResult
        async with _session(session_factory) as db:
            due = await f._unfinished_reference_due(db, claim.identity.run_id)
            await db.commit()
        return SweepResult(unfinished=due is not None, next_due=due)
    from app.services.chat_stream.retrieval import reconcile_turns_detailed

    return await reconcile_turns_detailed(
        chat,
        session_factory,
        member_id=claim.identity.member_id,
        character_id=claim.identity.character_id,
        run_id=claim.identity.run_id,
        strict=False,
        confirmed_closed=confirmed_closed,
    )


async def _process_claim(chat: ChatSvcClients, session_factory, claim):
    outcome = AttemptOutcome.RETRY
    try:
        if (get_settings().chat_event_driven_recovery_enabled
            and not claim.force_finalize and not claim.close_without_settlement
            and claim.lifecycle_operation_id is None):
            from app.models.chatting.chat_run_control_projection import ChatRunControlProjection
            async with _session(session_factory) as db:
                control = await db.get(ChatRunControlProjection, claim.identity.run_id)
                if (control is not None and control.status == "ACTIVE" and not control.admission_closed
                    and (control.turn_limit is None or control.used_turns < control.turn_limit)):
                    result = await f.finish_check(db, claim=claim, now=now())
                    await db.commit()
                    return result
        from app.services.conversation.finalization_lifecycle import process_if_enabled
        lifecycle_outcome = await process_if_enabled(chat, session_factory, claim)
        if lifecycle_outcome is not None:
            return lifecycle_outcome
        if claim.force_finalize:
            body = await _read_run(chat, session_factory, claim)
            if body is None:
                return await _run_unavailable(chat, session_factory, claim)
            if body["chapter"]["turnLimit"] is None:
                if body["chapter"]["status"] != "COMPLETED":
                    if not await chat_svc.close_run_on_exit(chat, claim.identity.member_id, claim.identity.run_id):
                        return await _retry(session_factory, claim, "CLOSE_UNAVAILABLE")
                    body = await _read_run(chat, session_factory, claim)
                if body is None or body["chapter"]["turnLimit"] is not None or body["chapter"]["status"] != "COMPLETED":
                    return await _retry(session_factory, claim, "CLOSE_UNCONFIRMED")
                outcome = await _retire_unjudged(chat, session_factory, claim, body=body)
                return outcome
        if claim.close_without_settlement:
            body = await _read_run(chat, session_factory, claim)
            if body is None:
                outcome = await _run_unavailable(chat, session_factory, claim)
                return outcome
            settled = chat_svc.normalize_settlement(body, run_id=claim.identity.run_id)
            if settled is not None:
                outcome = await _apply(chat, session_factory, claim, settled)
                return outcome
            if not _terminal_without_judgment(body):
                if body["chapter"]["status"] == "COMPLETED":
                    return await _retry(
                        session_factory, claim, "SETTLEMENT_UNAVAILABLE"
                    )
                closed = await chat_svc.close_run_on_exit(
                    chat,
                    claim.identity.member_id, claim.identity.run_id
                )
                if not closed:
                    return await _retry(session_factory, claim, "CLOSE_UNAVAILABLE")
                # Finalize can win the remote close race. Read the confirmed result
                # before retiring the job; never discard a committed judgment.
                body = await _read_run(chat, session_factory, claim)
                if body is None:
                    outcome = await _run_unavailable(chat, session_factory, claim)
                    return outcome
                settled = chat_svc.normalize_settlement(
                    body, run_id=claim.identity.run_id
                )
                if settled is not None:
                    outcome = await _apply(chat, session_factory, claim, settled)
                    return outcome
                if not _terminal_without_judgment(body):
                    return await _retry(session_factory, claim, "CLOSE_UNCONFIRMED")
            outcome = await _retire_unjudged(chat, session_factory, claim, body=body)
            return outcome
        if not claim.force_finalize:
            body = await _read_run(chat, session_factory, claim)
            if body is None:
                outcome = await _run_unavailable(chat, session_factory, claim)
                return outcome
            settled = chat_svc.normalize_settlement(body, run_id=claim.identity.run_id)
            if settled is not None:
                outcome = await _apply(chat, session_factory, claim, settled)
                return outcome
            if _terminal_without_judgment(body):
                outcome = await _retire_unjudged(chat, session_factory, claim, body=body)
                return outcome
            exhausted = (
                body["turn"]["remaining"] == 0
                or body["chapter"]["status"] != "ACTIVE"
            )
            if not exhausted:
                sweep = await _completed_turns_available(chat, session_factory, claim)
                if sweep.unfinished:
                    return await _retry(session_factory, claim, "GENERATION_PENDING", next_due=sweep.next_due)
                async with _session(session_factory) as db:
                    await f.begin_write(db)
                    outcome = await f.finish_check(db, claim=claim, now=now())
                    await db.commit()
                return outcome
        remote = await chat_svc.finalize_run(
            chat,
            claim.identity.member_id, claim.identity.run_id
        )
        if remote is None:
            body = await _read_run(chat, session_factory, claim)
            settled = (
                chat_svc.normalize_settlement(body, run_id=claim.identity.run_id)
                if body
                else None
            )
            if settled is not None:
                outcome = await _apply(chat, session_factory, claim, settled)
                return outcome
            if body and _terminal_without_judgment(body):
                outcome = await _retire_unjudged(chat, session_factory, claim, body=body)
                return outcome
            if body is None:
                # finalize 도 스냅샷도 못 받았다 — 404 확답이면 은퇴 관찰을 잇는다.
                outcome = await _run_unavailable(chat, session_factory, claim)
                return outcome
            if _assessment_blocked(body):
                # 정산이 평가 장벽(FINAL_BARRIER_TIMEOUT 등)에서 실패했고, chat-svc 가 빠진
                # 평가가 다시 나오지 않는다고 답했다. 재시도 대신 정산 없는 종료로 넘긴다.
                outcome = await _close_blocked(session_factory, claim, body)
                return outcome
            outcome = await _retry(session_factory, claim, "SETTLEMENT_UNAVAILABLE")
            return outcome
        outcome = await _apply(chat, session_factory, claim, remote)
        return outcome
    except asyncio.CancelledError:
        # The committed lease remains recoverable after request/process loss.
        raise
    except Exception as exc:
        logger.warning(
            "finalization.attempt_failed run_id=%s attempt=%s error_type=%s",
            claim.identity.run_id,
            claim.attempt_count,
            type(exc).__name__,
        )
        outcome = await _retry(session_factory, claim, "ATTEMPT_FAILED")
        return outcome


async def process_claim(chat: ChatSvcClients, session_factory, claim):
    started = time.monotonic()
    outcome = "cancelled"
    try:
        outcome = await _process_claim(chat, session_factory, claim)
        return outcome
    finally:
        logger.info(
            "finalization.attempt run_id=%s attempt=%s failure_count=%s outcome=%s elapsed_ms=%d",
            claim.identity.run_id, claim.attempt_count, claim.failure_count, outcome,
            (time.monotonic() - started) * 1000,
        )


def attempt_timeout_seconds(settings):
    from app.services.chat_stream.retrieval import MAX_RECONCILE_TURNS

    # Unlimited lane waits are not part of the attempt deadline: queueing is
    # bounded by the connection cap and by service time, not by a wait budget.
    wait = settings.chat_rest_wait_seconds if settings.chat_rest_wait_seconds is not None else 0.0
    # Serial worst case includes shared-lane wait before every request. The
    # local lookup fan-out is an optimization, never a lease-safety assumption.
    return max(
        MAX_RECONCILE_TURNS * (wait + settings.chat_svc_timeout_seconds)
        + 3 * (wait + settings.chat_svc_turn_timeout_seconds),
        2 * (wait + settings.chat_svc_turn_timeout_seconds)
        + 2 * (wait + settings.chat_svc_timeout_seconds),
    ) + (wait + settings.chat_svc_timeout_seconds) + timing.RUN_GONE_CONFIRM_ALLOWANCE_SECONDS


def lease_timeout_seconds(settings):
    operation = settings.call_finalization_db_timeout_seconds
    cleanup = 2 * settings.db_cleanup_timeout_seconds  # close + invalidate fallback
    transaction = 2 * operation + cleanup  # session deadline + active command drain
    # The DB clock is captured inside claim, before its commit and cleanup.
    # Allow the claim transaction, attempt, one cancellation drain, retry
    # transaction and 30s scheduling margin before another process may reclaim.
    return max(
        timing.DISPATCH_LEASE_FLOOR_SECONDS,
        attempt_timeout_seconds(settings)
        + 2 * transaction
        + operation
        + cleanup
        + timing.DISPATCH_LEASE_MARGIN_SECONDS,
    )


async def _session_retry(session_factory, claim, code):
    from app.services.conversation import call_session
    async with _session(session_factory) as db:
        result = await call_session.record_call_session_retry(db, claim=claim, error_code=code, now=now())
        await db.commit()
        return result


async def _session_rejected(session_factory, claim, code):
    from app.services.conversation import call_session
    logger.warning("call_session.rejected call_id=%s attempt=%s code=%s", claim.call_id, claim.attempt_count, code)
    async with _session(session_factory) as db:
        result = await call_session.record_call_session_rejected(db, claim=claim, error_code=code, now=now())
        await db.commit()
        return result


def _chat_error(response):
    try:
        body = response.json()
    except ValueError:
        return {}
    detail = body.get("detail") if isinstance(body, dict) else None
    error = detail.get("error") if isinstance(detail, dict) else None
    return error if isinstance(error, dict) else {}


async def process_call_session(chat: ChatSvcClients, session_factory, claim):
    from app.services.conversation import call_session
    request = claim.request
    try:
        rest = chat.lookup
        # The remote send is a network wait, not database occupancy. It is its own
        # phase so the reduced report never charges it to a DB stage.
        # Each stage is also published to the waiters on this call, which is how a
        # request's binding wait is attributed to the stage that actually held it.
        with command_stages.phase("http_send", command_kind="session"):
            with command_stages.session_command_stage(claim.call_id, "session_http"):
                response = await rest.post(
                    rest.session_path(request["character_uid"], request["stage_uid"]),
                    member_id=request["member_id"],
                    extra_headers={"Idempotency-Key": claim.idempotency_key},
                    json=request["body"],
                )
        if response is not None and 400 <= response.status_code < 500:
            # A 4xx is Chat refusing this fixed request. The request never changes,
            # so only an error Chat itself marks retryable is worth sending again.
            error = _chat_error(response)
            if error.get("retryable") is not True:
                code = error.get("code") or f"HTTP_{response.status_code}"
                return await _session_rejected(session_factory, claim, code)
        if response is None or response.status_code not in (200, 201):
            return await _session_retry(session_factory, claim, "SESSION_UNAVAILABLE")
        body = response.json()
        run_id = body.get("runId") or (body.get("run") or {}).get("runId")
        with command_stages.phase("http_send", command_kind="session", reason="identity_lookup"):
            with command_stages.session_command_stage(claim.call_id, "identity_lookup"):
                identity = await chat_svc.resolve_run_identity(chat, request["member_id"], request["character_id"], run_id) if run_id else None
        if identity is None:
            return await _session_retry(session_factory, claim, "SESSION_IDENTITY_UNAVAILABLE")
        with command_stages.phase("settlement_commit", command_kind="session"):
            with command_stages.session_command_stage(claim.call_id, "binding_commit"):
                async with _session(session_factory) as db:
                    result = await call_session.finish_call_session_bind(db, claim=claim, identity=identity, now=now())
                    await db.commit()
                    return result
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        logger.warning("call_session.attempt_failed call_id=%s attempt=%s error_type=%s", claim.call_id, claim.attempt_count, type(exc).__name__)
        return await _session_retry(session_factory, claim, "SESSION_ATTEMPT_FAILED")


# The kinds one dispatch consumer chooses between. They share the fixed consumer
# set, and end and check additionally share one durable table and one due order.
DISPATCH_KINDS = ("session", "end", "check")


class _KindRotation:
    """Round robin over the kinds that actually have due work, one per process.

    The previous policy was each consumer's own alternating flag, so which kind a
    freed slot took followed where that one consumer happened to be rather than
    which kinds were waiting, and an end could sit behind an arbitrarily long
    backlog of older checks. One rotation shared by the fixed consumers is what
    makes "both waiting, so alternate" a policy instead of a coincidence.
    """

    __slots__ = ("last",)

    def __init__(self):
        self.last = None

    def reset(self):
        self.last = None

    def reserve(self, waiting, *, prefer=None):
        """Take this pass's turn and return the order it should try.

        The turn is taken here rather than after the claim returns. Two consumers
        entering a pass in the same window would otherwise read the same `last`,
        derive the same order and go for the same kind, and `SKIP LOCKED` would
        simply hand the second one another row of that kind. That is the
        behaviour this rotation exists to replace, and it would come back under
        exactly the concurrency it was added for.

        Reserving is not a guarantee. The kind reserved here can turn out to have
        nothing left by the time the claim runs, in which case the pass falls
        through the rest of the order and `assign` records what it really took.
        """
        start = DISPATCH_KINDS.index(self.last) + 1 if self.last in DISPATCH_KINDS else 0
        rotated = DISPATCH_KINDS[start:] + DISPATCH_KINDS[:start]
        # A kind with nothing due keeps its place but goes last, so one waiting
        # kind still uses every slot instead of idling until its turn comes round.
        # It stays in the order at all so a lost claim race falls through to real
        # work rather than wasting the slot.
        order = tuple(sorted(rotated, key=lambda kind: kind not in waiting))
        if prefer in waiting:
            order = (prefer, *(kind for kind in order if kind != prefer))
        if waiting:
            self.last = order[0]
        return order

    def assign(self, kind):
        """Record the kind a pass actually took when it was not the reserved one."""
        self.last = kind


dispatch_rotation = _KindRotation()


async def _due_kinds(db, *, now):
    """Read which kinds have a due candidate. A read is not a lease.

    Nothing here claims, locks or reserves a row. The row this consumer runs is
    decided by the claim below, which another consumer may take first; the read
    only chooses which kind this consumer asks for.
    """
    from app.services.conversation import call_session

    probes = (
        select(literal(1)).where(call_session.due_session_condition(now)).exists(),
        select(literal(1)).where(f.due_run_condition(now, kind="end")).exists(),
        select(literal(1)).where(f.due_run_condition(now, kind="check")).exists(),
    )
    row = (await db.execute(select(*probes))).one()
    return frozenset(kind for kind, due in zip(DISPATCH_KINDS, row) if due)


async def _claim_next_kind(db, *, lease_seconds, prefer_session):
    """Choose a waiting kind, then let the existing claim take the durable lease.

    The write transaction opens before the candidate read so the claim that
    follows keeps the write ordering it had. The read is advisory and nothing
    more: `begin_write` only promotes the transaction on SQLite, and PostgreSQL
    under READ COMMITTED gives each statement its own snapshot, so the rows the
    read saw may be gone by the time the claim asks for them. The order below
    tolerates that instead of relying on a snapshot this does not hold.
    """
    from app.services.conversation import call_session

    await f.begin_write(db)
    waiting = await _due_kinds(db, now=await f.database_now(db, now()))
    if not waiting:
        return None
    order = dispatch_rotation.reserve(
        waiting, prefer="session" if prefer_session else None
    )
    reserved = order[0]
    for kind in order:
        if kind == "session":
            claim = await call_session.claim_due_call_session(
                db, now=now(), lease_seconds=lease_seconds
            )
        else:
            claim = await f.claim_due(
                db, now=now(), lease_seconds=lease_seconds, kind=kind
            )
        if claim is not None:
            # A pass that took what it reserved records nothing, because the
            # rotation already moved when it reserved; re-recording would undo a
            # concurrent pass's reservation made in between. Correcting a wrong
            # reservation does write `last`, so it can overwrite a reservation
            # another pass made in the same window and let both take the same
            # kind. That is the acknowledged cost of not wasting the slot, and it
            # is why the fairness guarantee holds only while the reserved kind
            # still has a row at claim time.
            if kind != reserved:
                dispatch_rotation.assign(kind)
            return claim
    return None


async def run_one_due(chat: ChatSvcClients, session_factory, *, run_id=None, call_id=None, prefer_session=False):
    """Claim and run one due command from the shared fixed consumer set.

    Session creation, end and check all draw from these consumers, so which kind
    a freed slot takes is a policy. `prefer_session` remains an explicit bias for
    a caller that wants one; the fixed consumer loop states no preference and
    lets the shared rotation answer. `run_id` still means this run or nothing,
    and `call_id` means this call's session request or nothing.
    """
    from contextlib import AsyncExitStack

    from app.services.conversation import call_session

    settings = get_settings()
    claim_started = time.monotonic()
    purpose: LifecyclePurpose | None = None
    claim_wait_ms = 0.0
    due_age_ms = 0.0
    execution_started: float | None = None
    outcome = "error"
    reason: str | None = "lifecycle_execution_error"
    # A consumer starts with no identity at all. Every field stays null until the
    # claim itself supplies it; nothing here is inferred.
    command_stages.bind()
    try:
        async with AsyncExitStack() as stack:
            # Nothing queues in front of this any more. The fixed consumer set is
            # the bound, so the phase now measures entering a pass rather than
            # waiting for a permit, and no runner_wait span is emitted because
            # there is no permit to wait for. What R03 wants is still visible:
            # a consumer that is busy elsewhere never reaches this phase at all.
            with command_stages.phase("dispatch_queue"):
                await stack.enter_async_context(dispatch_in_flight.running())
            deadline = attempt_timeout_seconds(settings)
            eligible_observed_ns = time.monotonic_ns()
            with command_stages.phase("dispatch_claim"):
                async with _session(session_factory) as db:
                    if run_id is not None:
                        # A run-targeted call stays exactly what it was: this run
                        # or nothing, with no session claim and no rotation.
                        claim = await f.claim_due(
                            db,
                            now=now(),
                            lease_seconds=lease_timeout_seconds(settings),
                            run_id=run_id,
                        )
                    elif call_id is not None:
                        claim = await call_session.claim_due_call_session(
                            db,
                            now=now(),
                            lease_seconds=lease_timeout_seconds(settings),
                            call_id=call_id,
                        )
                    else:
                        claim = await _claim_next_kind(
                            db,
                            lease_seconds=lease_timeout_seconds(settings),
                            prefer_session=prefer_session,
                        )
                    if claim is None:
                        await db.commit()
                        return False
                    is_session = isinstance(claim, call_session.CallSessionClaim)
                    purpose = (
                        "session"
                        if is_session
                        else "end"
                        if claim.force_finalize or claim.close_without_settlement
                        else "check"
                    )
                    # An expired lease reclaimed by another consumer arrives with a
                    # higher attempt_count, which is how retries stay separate
                    # samples instead of being averaged into the first attempt.
                    if is_session:
                        from app.models.chatting.call_finalization_intent import (
                            CallFinalizationIntent as Intent,
                        )

                        row = await db.get(Intent, claim.call_id)
                        due_at = row.session_available_at if row is not None else None
                        command_stages.rebind(
                            call_id=claim.call_id,
                            run_id=row.run_id if row is not None else None,
                            attempt=claim.attempt_count,
                        )
                    else:
                        row = await db.get(ChatRunFinalization, claim.identity.run_id)
                        due_at = row.available_at if row is not None else None
                        command_stages.rebind(
                            run_id=claim.identity.run_id,
                            operation_id=claim.lifecycle_operation_id,
                            attempt=claim.attempt_count,
                        )
                    await db.commit()
            claim_wait_ms = max(0.0, (time.monotonic() - claim_started) * 1000)
            if due_at is not None:
                due_age_ms = max(
                    0.0,
                    (now() - f._utc(due_at)).total_seconds() * 1000,
                )
            # due_at is a database wall clock value, so it says when the row claims
            # it became due and not when any process could observe that. The moment
            # this consumer actually saw it is the separate monotonic observation
            # below; no ready-transition commit time is known here, so it is null.
            command_stages.readiness(
                command_kind=purpose,
                due_at_source="database_default_now" if due_at is not None else "unknown",
                eligible_observed_ns=eligible_observed_ns,
                ready_commit_ns=None,
                due_age_ms=due_age_ms if due_at is not None else None,
            )
            # Each attempt receives attempt_timeout_seconds again rather than the
            # remaining share of the originating request's absolute deadline. The
            # sink resolves the originating request from the identity bound above,
            # so the record can compare the two whenever this process served that
            # request; the comparison is a measurement and changes no budget.
            command_stages.deadline(
                command_kind=purpose,
                absolute_deadline_ns=time.monotonic_ns() + int(deadline * 1e9),
                budget_seconds=deadline,
                budget_scope="attempt",
                request_budget_seconds=settings.chat_svc_turn_timeout_seconds,
            )
            execution_started = time.monotonic()
            try:
                with capacity_scope("finalization", purpose=purpose):
                    async with asyncio.timeout(deadline):
                        if is_session:
                            result = await process_call_session(chat, session_factory, claim)
                        else:
                            result = await process_claim(chat, session_factory, claim)
                outcome = getattr(
                    result, "value", "succeeded" if result else "retry"
                )
                reason = None
            except TimeoutError:
                outcome = "timeout"
                reason = "lifecycle_execution_timeout"
                if is_session:
                    await _session_retry(
                        session_factory, claim, "SESSION_ATTEMPT_TIMEOUT"
                    )
                else:
                    await _retry(session_factory, claim, "ATTEMPT_TIMEOUT")
            finally:
                worker = _worker_for(session_factory)
                if worker is not None:
                    worker.notify(
                        f"call:{claim.call_id}"
                        if is_session
                        else claim.identity.run_id
                    )
            return True
    except asyncio.CancelledError:
        if execution_started is not None:
            outcome = "cancelled"
            reason = "lifecycle_execution_cancelled"
        raise
    except BaseException:
        if execution_started is not None:
            outcome = "error"
            reason = "lifecycle_execution_error"
        raise
    finally:
        if purpose is not None and execution_started is not None:
            lifecycle_events.append(
                LifecycleExecutionEvent(
                    purpose=purpose,
                    active=dispatch_in_flight.active,
                    waiting=dispatch_in_flight.waiting,
                    due_age_ms=due_age_ms,
                    claim_wait_ms=claim_wait_ms,
                    execution_ms=max(
                        0.0, (time.monotonic() - execution_started) * 1000
                    ),
                    outcome=outcome,
                    reason=reason,
                )
            )


_workers = {}


async def dispatch_inline(chat: ChatSvcClients, session_factory, *, run_id=None, call_id=None):
    """Let the requester perform its own command's dispatch, right now.

    The command is already durable, so nothing here changes what happens if
    the request is lost: the lease it takes expires like any consumer's and a
    fixed consumer finishes the work. What changes is who does it first. A
    request that has just committed its intent does not wait for one of the
    fixed consumers to come round and then for a poll to notice the result; it
    claims its own command, sends it, and applies what Chat answers, on its own
    connection and without a background permit.

    It runs as a child task because a dispatch pass rebinds the command-stage
    identity to nothing and then to what it claims; the request's own binding
    must survive for the phases that follow. The child inherits the request's
    context, so its spans still carry the request id for joining.
    """
    if not get_settings().chat_inline_dispatch_enabled:
        return False
    task = asyncio.create_task(
        run_one_due(chat, session_factory, run_id=run_id, call_id=call_id),
        name=f"inline-dispatch:{run_id or call_id}",
    )
    try:
        return await task
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        # The durable command is untouched by a failed pass; the consumers own it.
        logger.warning("finalization.inline_dispatch_failed error_type=%s", type(exc).__name__)
        return False


def _worker_key(session_factory):
    # Request-created sessionmakers still share the lifespan engine/runner.
    return (asyncio.get_running_loop(), getattr(session_factory, "kw", {}).get("bind"))


def _worker_for(session_factory):
    return _workers.get(_worker_key(session_factory))


def wake_completion_consumers(session_factory):
    """Call after commit with the original factory, not a cleanup wrapper."""
    worker = _worker_for(session_factory)
    if worker is not None:
        worker.wake_completions()


async def _call_state(session_factory, member_id, call_id):
    async with _session(session_factory) as db:
        call = await db.get(VideoChatting, call_id)
        if call is None or call.member_id != member_id:
            raise CallNotFound()
        return await f.read_call_state(db, call_id=call_id)


async def wait_for_call_end(session_factory, *, member_id, call_id, timeout_seconds):
    deadline = time.monotonic() + timeout_seconds
    state = await _call_state(session_factory, member_id, call_id)
    worker = _worker_for(session_factory)
    if state.completed or state.failure_code or worker is None:
        return state
    try:
        async with worker.observe(
            state.run_id or f"call:{call_id}", purpose="end"
        ) as observation:
            while True:
                changed = observation.changed
                state = await _call_state(session_factory, member_id, call_id)
                remaining = deadline - time.monotonic()
                if state.completed or state.failure_code or remaining <= 0:
                    return state
                try:
                    await asyncio.wait_for(changed.wait(), remaining)
                except TimeoutError:
                    # Always read once more: remote completion may race timeout.
                    return await _call_state(session_factory, member_id, call_id)
    except CapacityExceeded:
        return await _call_state(session_factory, member_id, call_id)


async def _pending_run(session_factory, member_id, character_id):
    async with _session(session_factory) as db:
        run_id = await f.pending_barrier_run_id(db, member_id=member_id, character_id=character_id)
        if run_id:
            return run_id
        call_id = await f.pending_session_cleanup_call_id(db, member_id=member_id, character_id=character_id)
        return f"call:{call_id}" if call_id is not None else None


def _observer_capacity_error() -> ObserverCapacityExceeded:
    return ObserverCapacityExceeded()


async def wait_for_pair(
    session_factory,
    *,
    member_id,
    character_id,
    timeout_seconds,
    purpose: LifecyclePurpose = "check",
):
    deadline = time.monotonic() + timeout_seconds
    worker = _worker_for(session_factory)
    while True:
        run_id = await _pending_run(session_factory, member_id, character_id)
        if run_id is None:
            return True
        if worker is None or time.monotonic() >= deadline:
            return False
        # This request is now waiting for an earlier run of the same pair to
        # finish settling, which is a different reason from opening its own run.
        try:
            with command_stages.binding_wait("previous_call_barrier"):
                async with worker.observe(run_id, purpose=purpose) as observation:
                    changed = observation.changed
                    # Subscribe before the second read to close the completion race.
                    if await _pending_run(session_factory, member_id, character_id) != run_id:
                        continue
                    await asyncio.wait_for(changed.wait(), max(0, deadline - time.monotonic()))
        except TimeoutError:
            return await _pending_run(session_factory, member_id, character_id) is None
        except CapacityExceeded as exc:
            # A completed barrier wins even if another observer took the slot.
            if await _pending_run(session_factory, member_id, character_id) is None:
                return True
            raise _observer_capacity_error() from exc


class _Observation:
    def __init__(self):
        self.changed = asyncio.Event()
        self.references = 0
        self.fingerprint = None

    def notify(self):
        previous = self.changed
        self.changed = asyncio.Event()
        previous.set()


class FinalizationWorker:
    def __init__(self, session_factory, chat: ChatSvcClients, *, poll_seconds=1.0,
                 control_enabled=True, observers_enabled=True):
        # chat-svc 클라이언트는 진입점이 만들어 넘긴다(ADR-0035 X3).
        self._chat = chat
        self.control_enabled = control_enabled
        self.observers_enabled = observers_enabled
        self.session_factory = session_factory
        self.poll_seconds = poll_seconds
        self._wake = asyncio.Event()
        self._completion_wake = asyncio.Event()
        self.completion_revision = 0
        self._task = None
        self.observations = {}
        self._observer_count = 0
        self.observer_events: deque[ObserverEvent] = deque(maxlen=512)

    def start(self):
        if self._task is not None and not self._task.done():
            return
        key = _worker_key(self.session_factory)
        if key in _workers and _workers[key] is not self:
            raise RuntimeError("finalization runner already started for this engine")
        _workers[key] = self
        self._task = asyncio.create_task(self._run(), name="call-finalization")

    def wake(self):
        self._wake.set()

    def wake_completions(self):
        """Coalesce committed projection changes for the fixed control loops."""
        if self.control_enabled:
            self.completion_revision += 1
            self._completion_wake.set()

    async def wait_for_completion_change(self, revision, poll_seconds):
        # A signal received during a DB/HTTP batch must survive until its wait.
        # There is no suspension between checking the revision and clearing.
        if self.completion_revision != revision:
            return
        self._completion_wake.clear()
        try:
            async with asyncio.timeout(poll_seconds):
                await self._completion_wake.wait()
        except TimeoutError:
            pass

    def notify(self, run_id):
        observation = self.observations.get(run_id)
        if observation is not None:
            observation.notify()

    @asynccontextmanager
    async def observe(
        self, run_id, *, purpose: LifecyclePurpose = "check"
    ):
        started = time.monotonic()
        # An observer is a wait indicator, not a physical resource: it costs one
        # entry in `observations`, and the real ceiling is the DB connection and
        # HTTP slot budget, which rejects long before memory would. Waiting `end`
        # requests therefore hold no shared slot and cannot starve one another.
        observation = self.observations.setdefault(run_id, _Observation())
        observation.references += 1
        self._observer_count += 1
        self.wake()
        try:
            try:
                yield observation
            except asyncio.CancelledError:
                outcome, reason = "cancelled", "observer_cancelled"
                raise
            except BaseException:
                outcome, reason = "error", "observer_error"
                raise
            else:
                outcome, reason = "completed", None
        finally:
            self._observer_count -= 1
            observation.references -= 1
            if not observation.references:
                self.observations.pop(run_id, None)
            self.observer_events.append(
                ObserverEvent(
                    purpose,
                    self._observer_count,
                    0,
                    max(0.0, (time.monotonic() - started) * 1000),
                    outcome,
                    reason,
                )
            )

    async def stop(self):
        task = self._task
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            finally:
                self._task = None
                _workers.pop(_worker_key(self.session_factory), None)
                for observation in self.observations.values():
                    observation.notify()

    async def _run(self):
        adopt_role("background")
        from app.services.conversation.finalization_lifecycle import (
            consume_completions, consume_completion_acks,
        )

        from app.services.conversation.run_event_consumer import consume_events, consume_event_acks

        async with asyncio.TaskGroup() as group:
            if self.observers_enabled:
                group.create_task(self._observe_changes(), name="call-finalization-observers")
            if not self.control_enabled:
                return
            concurrency = get_settings().call_finalization_concurrency
            from app.services.conversation.event_driven_recovery import consume_recovery
            group.create_task(consume_recovery(self._chat, self.session_factory, poll_seconds=self.poll_seconds),
                              name="chat-generation-recovery")
            group.create_task(consume_events(self._chat, self.session_factory, poll_seconds=self.poll_seconds),
                              name="chat-run-event-consumer")
            group.create_task(consume_event_acks(self._chat, self.session_factory, poll_seconds=self.poll_seconds),
                              name="chat-run-event-acks")
            group.create_task(consume_completion_acks(self._chat, self.session_factory, poll_seconds=self.poll_seconds),
                              name="call-lifecycle-completion-acks")
            for index in range(concurrency):
                group.create_task(self._consume(), name=f"call-finalization-{index}")
            for index in range(concurrency):
                group.create_task(
                    consume_completions(
                        self._chat,
                        self.session_factory,
                        poll_seconds=self.poll_seconds,
                    ),
                    name=f"call-lifecycle-completions-{index}",
                )
            settings = get_settings()
            if settings.finalization_idle_sweep_enabled:
                from app.services.conversation.finalization_idle_sweep import run_idle_sweeps
                group.create_task(run_idle_sweeps(
                    self._chat,
                    self.session_factory, interval_seconds=settings.finalization_idle_sweep_interval_seconds,
                ), name="call-finalization-idle-sweep")
            if settings.stale_call_sweep_enabled:
                from app.services.conversation.stale_call_sweep import run_stale_call_sweeps
                group.create_task(run_stale_call_sweeps(
                    self._chat,
                    self.session_factory, interval_seconds=settings.stale_call_sweep_interval_seconds,
                ), name="call-stale-call-sweep")

    async def _consume(self):
        while True:
            self._wake.clear()
            try:
                # No per-consumer preference any more: which kind a freed slot
                # takes is the shared rotation's answer, not this task's turn.
                if await run_one_due(self._chat, self.session_factory):
                    continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("finalization.poll_failed error_type=%s", type(exc).__name__)
            try:
                await asyncio.wait_for(self._wake.wait(), self.poll_seconds)
            except TimeoutError:
                pass

    async def _observe_changes(self):
        # One bounded SELECT for all observed runs, including commits made by a
        # different process. Same-run /end and ensure_run waiters share it.
        while True:
            try:
                ids = tuple(self.observations)
                if ids:
                    from app.models.chatting.call_finalization_intent import CallFinalizationIntent as Intent
                    fingerprints = {}
                    for start in range(0, len(ids), _OBSERVE_CHUNK):
                        chunk = ids[start:start + _OBSERVE_CHUNK]
                        call_ids = [int(key[5:]) for key in chunk if key.startswith("call:")]
                        async with _session(self.session_factory) as db:
                            calls = (await db.execute(select(
                                Intent.call_id, Intent.run_id, Intent.session_attempt_count,
                                Intent.session_claim_token, Intent.session_last_error_code,
                                Intent.end_requested_at, Intent.completed_at,
                            ).where(Intent.call_id.in_(call_ids)))).all() if call_ids else []
                            rows = (await db.execute(select(
                                ChatRunFinalization.run_id, ChatRunFinalization.state,
                                ChatRunFinalization.request_version, ChatRunFinalization.attempt_count,
                                ChatRunFinalization.updated_at,
                            ).where(ChatRunFinalization.run_id.in_(chunk)))).all()
                        fingerprints.update({row[0]: tuple(row[1:]) for row in rows})
                        fingerprints.update({f"call:{row[0]}": tuple(row[1:]) for row in calls})
                    # Collected across every chunk first, then notified together, so a
                    # single polling pass still wakes all waiters it can see.
                    for run_id in ids:
                        observation = self.observations.get(run_id)
                        if observation is not None:
                            fingerprint = fingerprints.get(run_id)
                            if fingerprint != observation.fingerprint:
                                observation.fingerprint = fingerprint
                                observation.notify()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("finalization.observe_failed error_type=%s", type(exc).__name__)
            await asyncio.sleep(self.poll_seconds)


async def wait_for_call_session(session_factory, *, member_id, character_id, call_id, timeout_seconds):
    from app.models.chatting.call_finalization_intent import CallFinalizationIntent as Intent
    from app.services.conversation.call_session import call_session_rejected, ended_error

    async def read():
        async with _session(session_factory) as db:
            call = await db.get(VideoChatting, call_id)
            if call is None or (call.member_id, call.character_id) != (member_id, character_id):
                raise ValueError("CALL_IDENTITY_CONFLICT")
            intent = await db.get(Intent, call_id)
            # A rejected session closes its call, so it is read before the ended
            # check: the requester learns why the call cannot open, not that it ended.
            if intent and call_session_rejected(intent):
                if intent.session_last_error_code == "LOCALE_NOT_AVAILABLE":
                    raise LocaleNotAvailable(
                        (intent.session_request or {}).get("body", {}).get("locale", DEFAULT_CONTENT_LOCALE)
                    )
                return None
            if call.status != VideoChattingStatus.ACTIVE or (intent and intent.end_requested_at):
                raise ended_error()
            return intent.run_id if intent else None

    run_id = await read()
    worker = _worker_for(session_factory)
    if run_id or worker is None:
        return run_id
    deadline = time.monotonic() + timeout_seconds
    # This request is waiting for the API-owned session request to bind a run to
    # this call, not for an earlier run's end barrier. Which part of that command
    # it actually waited on is measured from the command's own published stages
    # when the wait ends, so the split is durations and not one sample.
    binding_started_ns = time.monotonic_ns()
    try:
        async with worker.observe(f"call:{call_id}", purpose="session") as observation:
            while True:
                changed = observation.changed
                run_id = await read()
                remaining = deadline - time.monotonic()
                if run_id or remaining <= 0:
                    return run_id
                try:
                    await asyncio.wait_for(changed.wait(), remaining)
                except TimeoutError:
                    return await read()
    except CapacityExceeded as exc:
        # Binding or end may have committed after the initial read. Preserve that
        # result before rejecting only this HTTP observer, not the durable job.
        run_id = await read()
        if run_id:
            return run_id
        raise _observer_capacity_error() from exc
    finally:
        command_stages.absorb_session_wait(call_id, started_ns=binding_started_ns)
