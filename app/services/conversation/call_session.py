"""Durable fixed session requests. Short DB transactions, never remote I/O."""

from __future__ import annotations

import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import and_, or_, select

from app.models.member.content_locale import (
    DEFAULT_CONTENT_LOCALE,
    SUPPORTED_CONTENT_LOCALES,
)
from app.services.common.retry_after import RETRY_AFTER_SECONDS
from app.models.chatting.call_finalization_intent import (
    CallFinalizationIntent as Intent,
)
from app.models.chatting.video_chatting import VideoChatting, VideoChattingStatus
from app.services.common import command_stages
from app.services.conversation import finalization as f
from app.services.conversation.finalization_policy import retry_delay_seconds


@dataclass(frozen=True, slots=True)
class CallSessionClaim:
    call_id: int
    idempotency_key: str
    request: dict
    lease_token: UUID
    lease_until: datetime
    attempt_count: int
    failure_count: int


def ended_error():
    return HTTPException(
        409,
        detail={"code": "CALL_FINALIZATION_IN_PROGRESS"},
        headers={"Retry-After": RETRY_AFTER_SECONDS},
    )


async def prepare_call_session_request(db, *, call_id: int, request: dict) -> None:
    call = await db.get(VideoChatting, call_id)
    if call is None:
        raise LookupError(call_id)
    await f.lock_pair(db, call.member_id, call.character_id)
    call = await f._call(db, call_id)
    await f.create_call_intent(db, call_id=call_id)
    intent = await f._intent(db, call_id)
    if call.status != VideoChattingStatus.ACTIVE or intent.end_requested_at or intent.completed_at:
        raise ended_error()
    if intent.run_id or intent.session_request is not None:
        return
    if await f.has_legacy_run_evidence(db, call_id=call_id):
        intent.session_last_error_code = "LEGACY_SESSION_RECOVERY_REQUIRED"
        await db.flush()
        return
    from app.models import Character, CharacterStage

    character = await db.get(Character, call.character_id)
    stage = await db.scalar(
        select(CharacterStage).where(
            CharacterStage.character_id == call.character_id,
            CharacterStage.stage_uid == UUID(request["stage_uid"]),
        )
    )
    if (
        request.get("version") != 1
        or request.get("member_id") != call.member_id
        or request.get("character_id") != call.character_id
        or request.get("character_uid") != str(character.character_uid)
        or stage is None
        or (call.character_stage_id is not None and call.character_stage_id != stage.id)
        or set(request)
        != {
            "version",
            "member_id",
            "character_id",
            "character_uid",
            "stage_uid",
            "body",
        }
        or not isinstance(request["body"], dict)
        or set(request["body"])
        - {"voiceId", "userDisplayName", "carryoverFromRunId", "background", "locale"}
        or request["body"].get("locale", DEFAULT_CONTENT_LOCALE)
        not in SUPPORTED_CONTENT_LOCALES
    ):
        raise ValueError("CALL_SESSION_REQUEST_INVALID")
    call.character_stage_id = stage.id
    intent.session_idempotency_key = uuid4().hex
    intent.session_request = deepcopy(request)
    await db.flush()


def due_session_condition(now: datetime):
    """The rows `claim_due_call_session` may take, shared with the candidate read.

    A dispatch consumer reads candidates per kind before it decides which kind to
    run. That read must describe exactly the same set as the claim, or the policy
    would choose a kind that then turns out to have nothing to take.
    """
    return and_(
        Intent.run_id.is_(None),
        Intent.completed_at.is_(None),
        Intent.session_request.is_not(None),
        Intent.session_available_at <= now,
        or_(Intent.session_claim_until.is_(None), Intent.session_claim_until <= now),
        or_(Intent.end_requested_at.is_(None), Intent.session_requested_at.is_not(None)),
    )


async def claim_due_call_session(
    db, *, now: datetime, lease_seconds: float, call_id: int | None = None
) -> CallSessionClaim | None:
    """Lease the next due session request, or exactly one call's when asked.

    A requester that performs its own dispatch names its call; it takes that
    row if it is due and unleased, and nothing otherwise, so it can never walk
    off with another caller's session.
    """
    await f.begin_write(db)
    now = await f.database_now(db, now)
    condition = due_session_condition(now)
    if call_id is not None:
        condition = and_(condition, Intent.call_id == call_id)
    row = await db.scalar(
        select(Intent)
        .where(condition)
        .order_by(Intent.session_available_at, Intent.call_id)
        .limit(1)
        .with_for_update(skip_locked=True)
        .execution_options(populate_existing=True)
    )
    if row is None:
        return None
    row.session_requested_at = row.session_requested_at or now
    row.session_claim_token = uuid4()
    row.session_claim_until = now + timedelta(seconds=lease_seconds)
    row.session_attempt_count += 1
    await db.flush()
    # session_available_at is a database wall clock value, so the claim publishes
    # where its due time came from rather than letting a reducer mistake it for a
    # commit observation. Only this claim's own attempt is asserted.
    command_stages.readiness(
        command_kind="session",
        due_at_source="database_default_now",
        eligible_observed_ns=None,
        ready_commit_ns=None,
    )
    return CallSessionClaim(
        row.call_id,
        row.session_idempotency_key,
        deepcopy(row.session_request),
        row.session_claim_token,
        row.session_claim_until,
        row.session_attempt_count,
        row.session_failure_count,
    )


async def _fenced(db, claim, now):
    request = claim.request
    await f.lock_pair(db, request["member_id"], request["character_id"])
    await f._call(db, claim.call_id)
    row = await f._intent(db, claim.call_id)
    now = await f.database_now(db, now)
    if (
        row is None
        or row.run_id is not None
        or row.completed_at is not None
        or row.session_claim_token != claim.lease_token
        or row.session_attempt_count != claim.attempt_count
        or row.session_claim_until is None
        or f._utc(row.session_claim_until) <= now
    ):
        return None, now
    return row, now


def _release(row):
    row.session_claim_token = None
    row.session_claim_until = None


async def finish_call_session_bind(
    db, *, claim: CallSessionClaim, identity, now: datetime
) -> bool:
    row, now = await _fenced(db, claim, now)
    if row is None:
        return False
    request = claim.request
    if (identity.member_id, identity.character_id, str(identity.stage_uid)) != (
        request["member_id"],
        request["character_id"],
        request["stage_uid"],
    ):
        raise ValueError("CALL_SESSION_IDENTITY_CONFLICT")
    await f.bind_call_run(db, call_id=claim.call_id, identity=identity)
    row.session_failure_count = 0
    row.session_last_error_code = None
    _release(row)
    await db.flush()
    # The binding commit is the only place a call id learns its run id. Publishing
    # the association here is what lets a report follow one request from session
    # due through API claim and the Chat response to this commit.
    command_stages.link(call_id=claim.call_id, run_id=identity.run_id,
                        attempt=claim.attempt_count)
    return True


def call_session_rejected(intent) -> bool:
    """Chat refused the fixed request for good and the call was closed for it."""
    return (
        intent.run_id is None
        and intent.completed_at is not None
        and intent.session_request is not None
        and intent.session_last_error_code is not None
    )


async def record_call_session_rejected(
    db, *, claim: CallSessionClaim, error_code: str, now: datetime
) -> bool:
    """Close the call whose fixed session request Chat will never accept.

    The request and its key are fixed, so sending it again can only get the same
    refusal. The call never had a run, which is the same close an end before the
    session claim takes: no settlement, a call_end marker, the call ENDED.
    """
    row, now = await _fenced(db, claim, now)
    if row is None:
        return False
    row.session_failure_count += 1
    row.session_last_error_code = re.sub("[^A-Z0-9_]", "_", error_code.upper())[:64]
    _release(row)
    call = await f._call(db, claim.call_id)
    await f._mark_call_completed(db, call=call, intent=row, now=now)
    await f.retire_closed_unbound(db, member_id=call.member_id, character_id=call.character_id)
    await db.flush()
    return True


async def record_call_session_retry(
    db, *, claim: CallSessionClaim, error_code: str, now: datetime
) -> bool:
    row, now = await _fenced(db, claim, now)
    if row is None:
        return False
    row.session_failure_count += 1
    row.session_last_error_code = re.sub("[^A-Z0-9_]", "_", error_code.upper())[:64]
    row.session_available_at = now + timedelta(
        seconds=retry_delay_seconds(
            error_code=error_code, failure_count=row.session_failure_count
        )
    )
    _release(row)
    await db.flush()
    return True
