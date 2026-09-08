"""Durable polling owns execution; HTTP waiters are optional observers/runners."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone

from sqlalchemy import select

from app.config import get_settings
from app.models.chatting.chat_run_finalization import ChatRunFinalization
from app.models.chatting.video_chatting import VideoChatting
from app.services.character import chat_svc
from app.services.conversation import finalization as f
from app.services.conversation.finalization_types import AttemptOutcome

logger = logging.getLogger(__name__)


def now():
    return datetime.now(timezone.utc)


async def _retry(session_factory, claim, code):
    async with session_factory() as db:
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
        claim.identity.chapter_uid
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

    async with session_factory() as db:
        character_uid = await db.scalar(
            select(Character.character_uid).where(
                Character.id == claim.identity.character_id
            )
        )
    if character_uid is None or body.get("characterUid") != str(character_uid):
        return None
    return body


async def _apply(session_factory, claim, remote):
    async with session_factory() as db:
        await f.begin_write(db)
        outcome = await f.ingest_settlement(db, claim=claim, remote=remote, now=now())
        await db.commit()
        return outcome


async def _retire_unjudged(session_factory, claim):
    async with session_factory() as db:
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
        session_factory,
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
                async with session_factory() as db:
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


async def run_one_due(session_factory, *, run_id=None):
    from app.services.chat_stream.retrieval import (
        MAX_LOOKUP_CONCURRENCY,
        MAX_RECONCILE_TURNS,
    )

    # Automatic attempts first recover one bounded batch of generation metadata.
    # Normal attempts may then perform three turn-timeout calls. Cleanup includes
    # close_run_on_exit's own GET and POST, which use the ordinary REST timeout.
    settings = get_settings()
    lookup_batches = (
        MAX_RECONCILE_TURNS + MAX_LOOKUP_CONCURRENCY - 1
    ) // MAX_LOOKUP_CONCURRENCY
    lease = max(
        90.0,
        lookup_batches * settings.chat_svc_timeout_seconds
        + 3 * settings.chat_svc_turn_timeout_seconds + 30.0,
        2 * settings.chat_svc_turn_timeout_seconds
        + 2 * settings.chat_svc_timeout_seconds
        + 30.0,
    )
    async with session_factory() as db:
        claim = await f.claim_due(db, now=now(), lease_seconds=lease, run_id=run_id)
        await db.commit()
    if claim is None:
        return False
    await process_claim(session_factory, claim)
    return True


async def wait_for_call_end(session_factory, *, member_id, call_id, timeout_seconds):
    deadline = time.monotonic() + timeout_seconds
    while True:
        async with session_factory() as db:
            call = await db.get(VideoChatting, call_id)
            if call is None or call.member_id != member_id:
                from fastapi import HTTPException

                raise HTTPException(404, detail="통화를 찾을 수 없습니다.")
            state = await f.read_call_state(db, call_id=call_id)
        if state.completed or not state.run_id or time.monotonic() >= deadline:
            return state
        try:
            # A disconnected HTTP waiter may cancel its attempt; the committed lease survives.
            async with asyncio.timeout(max(0, deadline - time.monotonic())):
                worked = await run_one_due(session_factory, run_id=state.run_id)
                if not worked:
                    await asyncio.sleep(min(0.1, max(0, deadline - time.monotonic())))
        except TimeoutError:
            return state


async def wait_for_pair(session_factory, *, member_id, character_id, timeout_seconds):
    deadline = time.monotonic() + timeout_seconds
    while True:
        async with session_factory() as db:
            run_id = await db.scalar(
                select(ChatRunFinalization.run_id)
                .where(
                    ChatRunFinalization.member_id == member_id,
                    ChatRunFinalization.character_id == character_id,
                    ChatRunFinalization.state.in_(["pending", "running"]),
                )
                .order_by(ChatRunFinalization.created_at)
                .limit(1)
            )
        if run_id is None:
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        try:
            async with asyncio.timeout(remaining):
                if not await run_one_due(session_factory, run_id=run_id):
                    await asyncio.sleep(min(0.1, remaining))
        except TimeoutError:
            return False


class FinalizationWorker:
    def __init__(self, session_factory, *, poll_seconds=1.0):
        self.session_factory = session_factory
        self.poll_seconds = poll_seconds
        self._wake = asyncio.Event()
        self._task = None

    def start(self):
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="call-finalization")

    def wake(self):
        self._wake.set()

    async def stop(self):
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            finally:
                self._task = None

    async def _run(self):
        while True:
            self._wake.clear()
            try:
                worked = await run_one_due(self.session_factory)
                if worked:
                    continue
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "finalization.poll_failed error_type=%s", type(exc).__name__
                )
            try:
                await asyncio.wait_for(self._wake.wait(), self.poll_seconds)
            except TimeoutError:
                pass
