"""받지 못한 모닝콜을 부재중 알림으로 남긴다.

회차가 받을 수 있는 시간(`MORNING_CALL_EXPIRY_SECONDS`) 안에 수락·거절되지 않고 만료되면,
그 회차 푸시가 실제로 접수된(SENT) 기기마다 부재중 푸시를 한 번 보낸다. 울린 적 없는 기기에
"놓쳤다"고 알리지 않기 위해서다.

부재중 푸시는 소리 없이 알림 센터에 남는다. iOS 는 같은 푸시로 앱을 깨워(content-available)
아직 울리고 있는 기기 알람(AlarmKit)을 멈춘다 — 깨워 줄지는 시스템이 정한다(최선 노력).
Android 는 data message 로 받아 앱이 울리던 알림을 걷고 부재중 알림을 띄운다.
"""

from datetime import datetime, timedelta

from sqlalchemy import select

from app.models import MemberDevice, OutboxEvent
from app.models.character.character import Character
from app.models.morning_call import MorningCallOccurrence as Occurrence
from app.models.morning_call import MorningCallSchedule as Schedule
from app.services.morning_call.device_alarms import token_hash
from app.services.morning_call.notification_copy import notification_copy
from app.services.morning_call.timing import database_now, utc

MISSED_EVENT_TYPE = "morning_call.missed"
#: 이 시간 안에 못 보내면 버린다. 반나절 지난 부재중은 알려도 쓸모가 없다.
MISSED_TTL = timedelta(hours=12)


async def enqueue_missed(db, occurrence, now, *, ring_event_type):
    """만료된 회차의 부재중 푸시를 예약한다. 호출자가 commit 한다."""
    rings = await db.scalars(
        select(OutboxEvent).where(
            OutboxEvent.event_type == ring_event_type,
            OutboxEvent.aggregate_id == occurrence.id,
            OutboxEvent.status == "SENT",
        )
    )
    for ring in rings:
        device_id = ring.payload["device_id"]
        db.add(
            OutboxEvent(
                event_type=MISSED_EVENT_TYPE,
                aggregate_type="morning_call",
                aggregate_id=occurrence.id,
                deduplication_key=f"morning-call-missed:{occurrence.id}:device:{device_id}",
                payload={
                    "device_id": device_id,
                    "token_hash": ring.payload["token_hash"],
                    "expires_at": (now + MISSED_TTL).isoformat(),
                },
                available_at=now,
            )
        )


async def prepare_missed(db, claim, settings):
    """부재중 푸시 직전 확인. 그 사이 받았거나 기기가 바뀌었으면 버린다."""
    from app.services.morning_call.delivery import retire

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
    expires_at = utc(datetime.fromisoformat(row.payload["expires_at"]))
    occurrence = await db.get(Occurrence, claim.occurrence_id)
    schedule = await db.get(Schedule, occurrence.schedule_id) if occurrence else None
    if schedule is None or occurrence.status != "expired" or expires_at <= now:
        retire(row, "NOT_AVAILABLE")
        return None
    if row.attempts > settings.morning_call_max_attempts:
        retire(row, "ATTEMPTS_EXHAUSTED")
        return None
    device = await db.get(MemberDevice, row.payload["device_id"])
    if (
        device is None
        or device.member_id != schedule.member_id
        or token_hash(device.fcm_token) != row.payload["token_hash"]
    ):
        retire(row, "DEVICE_CHANGED")
        return None
    character = await db.get(Character, schedule.character_id)
    _, _, title, body = await notification_copy(
        db, schedule.member_id, schedule.character_id, character.name if character else None
    )
    row.locked_until = now + timedelta(seconds=settings.morning_call_lease_seconds)
    return dict(
        token=device.fcm_token,
        title=title,
        body=body,
        expires_at=expires_at,
        data={
            "type": "morning_call_missed",
            # Android 는 data message 만 받으므로 문구도 data 로 넘긴다.
            "title": title,
            "body": body,
            "occurrence_id": str(occurrence.id),
            "character_id": str(schedule.character_id),
            "scheduled_at": utc(occurrence.scheduled_at).isoformat(),
        },
    )
