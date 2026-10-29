import logging
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select

from app.models import Member, MemberDevice, OutboxEvent
from app.models.morning_call import MorningCallOccurrence as Occurrence
from app.models.morning_call import MorningCallSchedule as Schedule
from app.services.morning_call.device_alarms import token_hash  # noqa: F401 (기존 import 경로 유지)
from app.services.morning_call.missed import enqueue_missed
from app.services.morning_call.service import require_eligible
from app.services.morning_call.timing import database_now, next_fire, utc
from app.services.viewer import device_viewer

EVENT_TYPE = "morning_call.push"
logger = logging.getLogger(__name__)


async def eligible_devices(db, schedule, devices):
    """이 예약의 모닝콜을 받을 수 있는 기기만. 기기마다 그 기기 플랫폼으로 자격을 본다.

    판정은 같은 보는 쪽이면 한 번만 한다(같은 회원의 기기는 플랫폼만 다르다).
    """
    member = await db.get(Member, schedule.member_id)
    verdicts = {}
    eligible = []
    for device in devices:
        viewer = device_viewer(device.device_type, member)
        if viewer not in verdicts:
            try:
                await require_eligible(
                    db, schedule.member_id, schedule.character_id, viewer=viewer
                )
                verdicts[viewer] = True
            except HTTPException:
                verdicts[viewer] = False
        if verdicts[viewer]:
            eligible.append(device)
    return eligible


async def schedule_due(db, settings):
    """호출자가 commit한다. 회차·기기별 outbox·다음 시각을 함께 저장한다."""
    now = await database_now(db)
    rows = list(
        await db.scalars(
            select(Schedule)
            .where(
                Schedule.enabled.is_(True),
                Schedule.next_fire_at <= now,
            )
            .order_by(Schedule.next_fire_at, Schedule.id)
            .limit(settings.morning_call_batch_size)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
    )
    for schedule in rows:
        scheduled_at = utc(schedule.next_fire_at)
        expires_at = scheduled_at + timedelta(
            seconds=settings.morning_call_expiry_seconds
        )
        state = "expired" if expires_at <= now else "pending"
        devices = []
        if state == "pending":
            devices = list(
                await db.scalars(
                    select(MemberDevice).where(
                        MemberDevice.member_id == schedule.member_id
                    )
                )
            )
            if not devices:
                state = "no_devices"
            else:
                devices = await eligible_devices(db, schedule, devices)
                if not devices:
                    state = "cancelled"
        # 일정 변경으로 같은 시각을 다시 예약해도 같은 회차를 재발송하지 않는다.
        existing = await db.scalar(
            select(Occurrence.id).where(
                Occurrence.schedule_id == schedule.id,
                Occurrence.scheduled_at == scheduled_at,
            )
        )
        if existing is None:
            occurrence = Occurrence(
                schedule_id=schedule.id,
                schedule_revision=schedule.revision,
                scheduled_at=scheduled_at,
                expires_at=expires_at,
                status=state,
            )
            db.add(occurrence)
            await db.flush()
            if state == "pending":
                for device in devices:
                    db.add(
                        OutboxEvent(
                            event_type=EVENT_TYPE,
                            aggregate_type="morning_call",
                            aggregate_id=occurrence.id,
                            deduplication_key=f"morning-call:{occurrence.id}:device:{device.id}",
                            payload={
                                "device_id": device.id,
                                "token_hash": token_hash(device.fcm_token),
                            },
                            available_at=now,
                        )
                    )
        schedule.next_fire_at = next_fire(
            minute_of_day=schedule.minute_of_day,
            timezone_name=schedule.timezone,
            weekdays_mask=schedule.weekdays_mask,
            after=now,
        )
        schedule.updated_at = now
    # 발송 접수와 사용자 응답은 별개다. 발송 성공 후에도 미응답 회차는 만료된다.
    expired = list(
        await db.scalars(
            select(Occurrence)
            .where(
                Occurrence.status == "pending",
                Occurrence.expires_at <= now,
            )
            .order_by(Occurrence.expires_at, Occurrence.id)
            .limit(settings.morning_call_batch_size)
            .with_for_update(skip_locked=True)
        )
    )
    for occurrence in expired:
        occurrence.status = "expired"
        # 울렸는데 받지 않았다 — 울린 기기마다 부재중 알림을 남긴다.
        await enqueue_missed(db, occurrence, now, ring_event_type=EVENT_TYPE)
    await db.flush()
    return len(rows) + len(expired)
