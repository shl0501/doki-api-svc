import asyncio
import logging
import random
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import delete, or_, select

from app.models import MemberDevice, OutboxEvent
from app.models.morning_call import MorningCallOccurrence as Occurrence
from app.models.morning_call import MorningCallSchedule as Schedule
from app.services.common.db_work_budget import db_work_session
from app.services.morning_call.scheduler import EVENT_TYPE, token_hash
from app.services.morning_call.service import actionable, require_eligible
from app.services.morning_call.timing import database_now, utc
from app.services.morning_call.transport import DeliveryResult

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Claim:
    id: int
    occurrence_id: int
    token: UUID


async def claim_due(db, settings):
    now = await database_now(db)
    row = await db.scalar(
        select(OutboxEvent)
        .where(
            OutboxEvent.event_type == EVENT_TYPE,
            or_(
                (OutboxEvent.status == "PENDING") & (OutboxEvent.available_at <= now),
                (OutboxEvent.status == "PROCESSING")
                & (OutboxEvent.locked_until <= now),
            ),
        )
        .order_by(OutboxEvent.available_at, OutboxEvent.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if row is None:
        return None
    row.status = "PROCESSING"
    row.attempts += 1
    row.lease_token = uuid4()
    row.locked_at = now
    row.locked_until = now + timedelta(seconds=settings.morning_call_lease_seconds)
    await db.flush()
    return Claim(row.id, row.aggregate_id, row.lease_token)


def retire(row, code):
    row.status = "DEAD"
    row.last_error = code
    row.lease_token = row.locked_at = row.locked_until = None


async def prepare(db, claim, settings):
    schedule_id = await db.scalar(
        select(Occurrence.schedule_id).where(Occurrence.id == claim.occurrence_id)
    )
    schedule = (
        await db.scalar(
            select(Schedule).where(Schedule.id == schedule_id).with_for_update()
        )
        if schedule_id
        else None
    )
    occurrence = await db.scalar(
        select(Occurrence).where(Occurrence.id == claim.occurrence_id).with_for_update()
    )
    row = await db.scalar(
        select(OutboxEvent).where(OutboxEvent.id == claim.id).with_for_update()
    )
    now = await database_now(db)
    if (
        row is None
        or row.status != "PROCESSING"
        or row.lease_token != claim.token
        or utc(row.locked_until) <= now
    ):
        return None
    if (
        schedule is None
        or occurrence is None
        or not actionable(schedule, occurrence, now)
    ):
        retire(row, "NOT_AVAILABLE")
        return None
    if row.attempts > settings.morning_call_max_attempts:
        retire(row, "ATTEMPTS_EXHAUSTED")
        return None
    try:
        character = await require_eligible(
            db, schedule.member_id, schedule.character_id
        )
    except HTTPException:
        occurrence.status = "cancelled"
        retire(row, "NOT_ELIGIBLE")
        return None
    device = await db.get(MemberDevice, row.payload["device_id"])
    if (
        device is None
        or device.member_id != schedule.member_id
        or token_hash(device.fcm_token) != row.payload["token_hash"]
    ):
        retire(row, "DEVICE_CHANGED")
        return None
    # 실제 외부 작업 직전 짧은 준비 transaction에서 lease를 갱신한다.
    row.locked_until = now + timedelta(seconds=settings.morning_call_lease_seconds)
    return dict(
        token=device.fcm_token,
        title=character.name or "모닝콜",
        body="좋은 아침! 일어날 시간이야.",
        expires_at=utc(occurrence.expires_at),
        data={
            "type": "morning_call",
            "occurrence_id": str(occurrence.id),
            "character_id": str(schedule.character_id),
            "expires_at": utc(occurrence.expires_at).isoformat(),
        },
    )


async def finish(db, claim, result, settings):
    row = await db.scalar(
        select(OutboxEvent).where(OutboxEvent.id == claim.id).with_for_update()
    )
    now = await database_now(db)
    if (
        row is None
        or row.status != "PROCESSING"
        or row.lease_token != claim.token
        or utc(row.locked_until) <= now
    ):
        return False
    occurrence = await db.get(Occurrence, claim.occurrence_id)
    if result.accepted:
        row.status = "SENT"
        row.delivered_at = now
        row.provider_message_id = result.message_id
        row.last_error = None
    elif (
        result.retryable
        and row.attempts < settings.morning_call_max_attempts
        and occurrence is not None
        and occurrence.status == "pending"
        and utc(occurrence.expires_at) > now
    ):
        delay = max(
            result.retry_after_seconds, min(30, 2 ** min(row.attempts, 5))
        ) + random.uniform(0, 1)
        row.available_at = min(
            now + timedelta(seconds=delay), utc(occurrence.expires_at)
        )
        row.status = "PENDING"
        row.last_error = result.code
    else:
        retire(row, result.code)
    row.lease_token = row.locked_at = row.locked_until = None
    # 토큰 이전과 경쟁해도 새 소유자의 등록을 삭제하지 않는다.
    if result.invalid_token:
        schedule = (
            await db.get(Schedule, occurrence.schedule_id) if occurrence else None
        )
        device = await db.get(MemberDevice, row.payload["device_id"])
        if (
            schedule
            and device
            and device.member_id == schedule.member_id
            and token_hash(device.fcm_token) == row.payload["token_hash"]
        ):
            await db.execute(
                delete(MemberDevice).where(
                    MemberDevice.id == device.id,
                    MemberDevice.member_id == schedule.member_id,
                    MemberDevice.fcm_token == device.fcm_token,
                )
            )
    logger.info(
        "morning_call.delivery event_id=%s status=%s code=%s",
        row.id,
        row.status,
        result.code,
    )
    return True


async def deliver_one(factory, settings, sender):
    async with db_work_session("background", factory) as db:
        claim = await claim_due(db, settings)
        await db.commit()
    if claim is None:
        return False
    async with db_work_session("background", factory) as db:
        payload = await prepare(db, claim, settings)
        await db.commit()
    if payload is None:
        return True
    try:
        async with asyncio.timeout(settings.morning_call_lease_seconds / 2):
            result = await sender.send(**payload)
    except Exception as exc:
        # 예외 본문에 토큰이 포함될 수 있어 종류만 기록한다.
        logger.warning(
            "morning_call.transport_failure event_id=%s type=%s",
            claim.id,
            type(exc).__name__,
        )
        result = DeliveryResult(code="TRANSPORT_ERROR")
    async with db_work_session("background", factory) as db:
        await finish(db, claim, result, settings)
        await db.commit()
    return True
