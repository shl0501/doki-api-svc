"""A bounded durable runner owns execution; HTTP waiters only observe it."""

from __future__ import annotations

import asyncio
import logging
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from functools import wraps

from sqlalchemy import select

from app.config import get_settings
from app.services.common.capacity import BoundedBudget, CapacityExceeded, capacity_scope
from app.models.chatting.chat_run_finalization import ChatRunFinalization
from app.models.chatting.video_chatting import VideoChatting
from app.services.character import chat_svc
from app.services.conversation import finalization as f
from app.services.conversation.finalization_types import AttemptOutcome

logger = logging.getLogger(__name__)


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
    timeout = get_settings().db_cleanup_timeout_seconds
    if interrupted:
        async with asyncio.timeout(timeout):
            await db.invalidate()
        return
    try:
        async with asyncio.timeout(timeout):
            await db.close()
    except Exception:
        # A failed/timed-out rollback must not return an uncertain connection.
        # The asyncpg adapter terminates invalidated connections after at most
        # its 2s graceful-close allowance, including on cancellation.
        async with asyncio.timeout(timeout):
            await db.invalidate()
        raise


@asynccontextmanager
async def _session(session_factory):
    # AsyncSession.__aexit__ shields close but can return cancellation before the
    # spawned close completes. Own and drain that cleanup task explicitly so
    # a stopped runner/waiter cannot leave a checkout behind.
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
        closing = asyncio.create_task(_close_session(db, interrupted))
        # Cleanup failure must never turn a canceled runner into an ordinary
        # retryable failure that its polling loop would swallow and continue.
        cancelled = body_cancelled
        while not closing.done():
            try:
                await asyncio.shield(closing)
            except asyncio.CancelledError:
                cancelled = True
            except Exception:
                break
        try:
            closing.result()
        except Exception as exc:
            if cancelled:
                logger.warning("finalization.cleanup_failed error_type=%s", type(exc).__name__)
            raise
        finally:
            if cancelled:
                raise asyncio.CancelledError


async def _retry(session_factory, claim, code):
    async with _session(session_factory) as db:
        await f.begin_write(db)
        result = await f.record_retry(db, claim=claim, error_code=code, now=now())
        await db.commit()
        logger.info(
            "finalization.retry run_id=%s attempt=%s code=%s delay_seconds=%s outcome=%s",
            claim.identity.run_id,
            claim.attempt_count,
            code,
            min(60, 2 ** min(max(0, claim.attempt_count - 1), 6)),
            result,
        )
        return result


async def _read_run(session_factory, claim):
    body = await chat_svc._run_body(
        claim.identity.member_id,
        claim.identity.run_id,
        timeout=get_settings().chat_svc_turn_timeout_seconds,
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
    return body


async def _apply(session_factory, claim, remote):
    async with _session(session_factory) as db:
        await f.begin_write(db)
        outcome = await f.ingest_settlement(db, claim=claim, remote=remote, now=now())
        await db.commit()
        return outcome


async def _retire_unjudged(session_factory, claim):
    async with _session(session_factory) as db:
        await f.begin_write(db)
        outcome = await f.finish_abandoned(db, claim=claim, now=now())
        await db.commit()
        return outcome


def _terminal_without_judgment(body):
    """Only validated ABANDONED or completed FREE_CHAT may retire unjudged."""
    chapter = body["chapter"]
    return chapter["status"] == "ABANDONED" or (
        chapter["status"] == "COMPLETED" and chapter["turnLimit"] is None
    )


async def _completed_turns_available(session_factory, claim):
    from app.services.chat_stream.retrieval import reconcile_turns

    return await reconcile_turns(
        lambda: _session(session_factory),
        member_id=claim.identity.member_id,
        character_id=claim.identity.character_id,
        run_id=claim.identity.run_id,
        strict=False,
    )


async def process_claim(session_factory, claim):
    started = time.monotonic()
    outcome = AttemptOutcome.RETRY
    try:
        if claim.close_without_settlement:
            body = await _read_run(session_factory, claim)
            if body is None:
                return await _retry(session_factory, claim, "RUN_UNAVAILABLE")
            settled = chat_svc.normalize_settlement(body, run_id=claim.identity.run_id)
            if settled is not None:
                outcome = await _apply(session_factory, claim, settled)
                return outcome
            if not _terminal_without_judgment(body):
                if body["chapter"]["status"] == "COMPLETED":
                    return await _retry(
                        session_factory, claim, "SETTLEMENT_UNAVAILABLE"
                    )
                closed = await chat_svc.close_run_on_exit(
                    claim.identity.member_id, claim.identity.run_id
                )
                if not closed:
                    return await _retry(session_factory, claim, "CLOSE_UNAVAILABLE")
                # Finalize can win the remote close race. Read the confirmed result
                # before retiring the job; never discard a committed judgment.
                body = await _read_run(session_factory, claim)
                if body is None:
                    return await _retry(session_factory, claim, "RUN_UNAVAILABLE")
                settled = chat_svc.normalize_settlement(
                    body, run_id=claim.identity.run_id
                )
                if settled is not None:
                    outcome = await _apply(session_factory, claim, settled)
                    return outcome
                if not _terminal_without_judgment(body):
                    return await _retry(session_factory, claim, "CLOSE_UNCONFIRMED")
            outcome = await _retire_unjudged(session_factory, claim)
            return outcome
        if not claim.force_finalize:
            if not await _completed_turns_available(session_factory, claim):
                return await _retry(session_factory, claim, "GENERATION_PENDING")
            body = await _read_run(session_factory, claim)
            if body is None:
                return await _retry(session_factory, claim, "RUN_UNAVAILABLE")
            settled = chat_svc.normalize_settlement(body, run_id=claim.identity.run_id)
            if settled is not None:
                outcome = await _apply(session_factory, claim, settled)
                return outcome
            if _terminal_without_judgment(body):
                outcome = await _retire_unjudged(session_factory, claim)
                return outcome
            limit = body["chapter"]["turnLimit"]
            exhausted = (
                (
                    limit is not None
                    and claim.requested_turn_no is not None
                    and claim.requested_turn_no >= limit
                )
                or body["turn"]["remaining"] == 0
                or body["chapter"]["status"] != "ACTIVE"
            )
            if not exhausted:
                async with _session(session_factory) as db:
                    await f.begin_write(db)
                    outcome = await f.finish_check(db, claim=claim, now=now())
                    await db.commit()
                return outcome
        remote = await chat_svc.finalize_run(
            claim.identity.member_id, claim.identity.run_id
        )
        if remote is None:
            body = await _read_run(session_factory, claim)
            settled = (
                chat_svc.normalize_settlement(body, run_id=claim.identity.run_id)
                if body
                else None
            )
            if settled is not None:
                outcome = await _apply(session_factory, claim, settled)
                return outcome
            if body and _terminal_without_judgment(body):
                outcome = await _retire_unjudged(session_factory, claim)
                return outcome
            outcome = await _retry(session_factory, claim, "SETTLEMENT_UNAVAILABLE")
            return outcome
        outcome = await _apply(session_factory, claim, remote)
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
    finally:
        logger.info(
            "finalization.attempt run_id=%s attempt=%s outcome=%s elapsed_ms=%d",
            claim.identity.run_id,
            claim.attempt_count,
            outcome,
            (time.monotonic() - started) * 1000,
        )


def attempt_timeout_seconds(settings):
    from app.services.chat_stream.retrieval import MAX_RECONCILE_TURNS

    wait = settings.chat_rest_wait_seconds
    # Serial worst case includes shared-lane wait before every request. The
    # local lookup fan-out is an optimization, never a lease-safety assumption.
    return max(
        MAX_RECONCILE_TURNS * (wait + settings.chat_svc_timeout_seconds)
        + 3 * (wait + settings.chat_svc_turn_timeout_seconds),
        2 * (wait + settings.chat_svc_turn_timeout_seconds)
        + 2 * (wait + settings.chat_svc_timeout_seconds),
    ) + 10.0


def lease_timeout_seconds(settings):
    operation = settings.call_finalization_db_timeout_seconds
    cleanup = 2 * settings.db_cleanup_timeout_seconds  # close + invalidate fallback
    transaction = 2 * operation + cleanup  # session deadline + active command drain
    # The DB clock is captured inside claim, before its commit and cleanup.
    # Allow the claim transaction, attempt, one cancellation drain, retry
    # transaction and 30s scheduling margin before another process may reclaim.
    return max(90.0, attempt_timeout_seconds(settings) + 2 * transaction + operation + cleanup + 30)


async def run_one_due(session_factory, *, run_id=None):
    """One bounded runner iteration, also used by offline recovery/tests."""
    settings = get_settings()
    async with _execution_budget().permit():
        deadline = attempt_timeout_seconds(settings)
        async with _session(session_factory) as db:
            claim = await f.claim_due(
                db, now=now(), lease_seconds=lease_timeout_seconds(settings), run_id=run_id
            )
            await db.commit()
        if claim is None:
            return False
        try:
            with capacity_scope("finalization"):
                async with asyncio.timeout(deadline):
                    await process_claim(session_factory, claim)
        except TimeoutError:
            await _retry(session_factory, claim, "ATTEMPT_TIMEOUT")
        finally:
            worker = _worker_for(session_factory)
            if worker is not None:
                worker.notify(claim.identity.run_id)
        return True


_execution = None
_execution_loop = None


def _execution_budget():
    global _execution, _execution_loop
    loop = asyncio.get_running_loop()
    if _execution is None or _execution_loop is not loop:
        settings = get_settings()
        _execution = BoundedBudget(settings.call_finalization_concurrency,
                                   max_waiters=settings.call_finalization_concurrency,
                                   wait_seconds=settings.chat_rest_wait_seconds)
        _execution_loop = loop
    return _execution


_workers = {}


def _worker_key(session_factory):
    # Request-created sessionmakers still share the lifespan engine/runner.
    return (asyncio.get_running_loop(), getattr(session_factory, "kw", {}).get("bind"))


def _worker_for(session_factory):
    return _workers.get(_worker_key(session_factory))


async def _call_state(session_factory, member_id, call_id):
    async with _session(session_factory) as db:
        call = await db.get(VideoChatting, call_id)
        if call is None or call.member_id != member_id:
            from fastapi import HTTPException
            raise HTTPException(404, detail="통화를 찾을 수 없습니다.")
        return await f.read_call_state(db, call_id=call_id)


async def wait_for_call_end(session_factory, *, member_id, call_id, timeout_seconds):
    deadline = time.monotonic() + timeout_seconds
    state = await _call_state(session_factory, member_id, call_id)
    worker = _worker_for(session_factory)
    if state.completed or not state.run_id or worker is None:
        return state
    try:
        async with worker.observe(state.run_id) as observation:
            while True:
                changed = observation.changed
                state = await _call_state(session_factory, member_id, call_id)
                remaining = deadline - time.monotonic()
                if state.completed or remaining <= 0:
                    return state
                try:
                    await asyncio.wait_for(changed.wait(), remaining)
                except TimeoutError:
                    # Always read once more: remote completion may race timeout.
                    return await _call_state(session_factory, member_id, call_id)
    except CapacityExceeded:
        return state


async def _pending_run(session_factory, member_id, character_id):
    async with _session(session_factory) as db:
        return await db.scalar(
            select(ChatRunFinalization.run_id)
            .where(ChatRunFinalization.member_id == member_id,
                   ChatRunFinalization.character_id == character_id,
                   ChatRunFinalization.state.in_(["pending", "running"]))
            .order_by(ChatRunFinalization.created_at).limit(1)
        )


async def wait_for_pair(session_factory, *, member_id, character_id, timeout_seconds):
    deadline = time.monotonic() + timeout_seconds
    worker = _worker_for(session_factory)
    while True:
        run_id = await _pending_run(session_factory, member_id, character_id)
        if run_id is None:
            return True
        if worker is None or time.monotonic() >= deadline:
            return False
        try:
            async with worker.observe(run_id) as observation:
                changed = observation.changed
                # Subscribe before the second read to close the completion race.
                if await _pending_run(session_factory, member_id, character_id) != run_id:
                    continue
                await asyncio.wait_for(changed.wait(), max(0, deadline - time.monotonic()))
        except (TimeoutError, CapacityExceeded):
            return await _pending_run(session_factory, member_id, character_id) is None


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
    def __init__(self, session_factory, *, poll_seconds=1.0):
        self.session_factory = session_factory
        self.poll_seconds = poll_seconds
        self._wake = asyncio.Event()
        self._task = None
        self.observations = {}
        self._observer_count = 0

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

    def notify(self, run_id):
        observation = self.observations.get(run_id)
        if observation is not None:
            observation.notify()

    @asynccontextmanager
    async def observe(self, run_id):
        if self._observer_count >= get_settings().call_finalization_max_observers:
            raise CapacityExceeded("finalization observer capacity full")
        observation = self.observations.setdefault(run_id, _Observation())
        observation.references += 1
        self._observer_count += 1
        self.wake()
        try:
            yield observation
        finally:
            self._observer_count -= 1
            observation.references -= 1
            if not observation.references:
                self.observations.pop(run_id, None)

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
        async with asyncio.TaskGroup() as group:
            for index in range(get_settings().call_finalization_concurrency):
                group.create_task(self._consume(), name=f"call-finalization-{index}")
            group.create_task(self._observe_changes(), name="call-finalization-observers")

    async def _consume(self):
        while True:
            self._wake.clear()
            try:
                if await run_one_due(self.session_factory):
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
                    async with _session(self.session_factory) as db:
                        rows = (await db.execute(select(
                            ChatRunFinalization.run_id, ChatRunFinalization.state,
                            ChatRunFinalization.request_version, ChatRunFinalization.attempt_count,
                            ChatRunFinalization.updated_at,
                        ).where(ChatRunFinalization.run_id.in_(ids)))).all()
                    fingerprints = {row[0]: tuple(row[1:]) for row in rows}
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
