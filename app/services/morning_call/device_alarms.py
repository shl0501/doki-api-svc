"""기기 알람(iOS AlarmKit)으로 울리는 모닝콜.

iOS 앱은 서버 예약을 기기 알람으로 똑같이 걸어 둔다. 그 기기에 회차 푸시까지 소리로 보내면
알람과 푸시 소리가 겹친다. 그래서 앱이 "이 예약은 이 버전으로 알람을 걸었다"고 알려 온
기기·예약·버전에만 회차 푸시를 소리 없이 보낸다. 표시는 기기(`member_device`) 단위다 —
같은 회원의 다른 기기(Android, 알람 권한을 거부한 iOS)는 표시가 없어 지금처럼 소리 푸시를 받는다.

판단이 어긋날 때는 늘 **소리를 내는 쪽**으로 기운다. 버전이 다르면(다른 기기에서 일정을
바꿨는데 이 기기가 아직 모르면) 그 기기 알람은 옛 시각에 걸려 있으므로 소리 푸시를 보낸다.

일정이 바뀌면 표시가 있는 기기에 조용한 동기화 푸시(content-available)를 보내 알람을 다시
맞추게 한다. iOS 가 앱을 백그라운드에서 깨워 줄지는 보장되지 않는다(최선 노력).
"""

import hashlib
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import select

from app.models import MemberDevice, OutboxEvent
from app.models.morning_call import MorningCallSchedule as Schedule

SYNC_EVENT_TYPE = "morning_call.alarm_sync"
#: 동기화 푸시를 이 시간 안에 못 보내면 버린다. 다음 앱 실행 때 어차피 다시 맞춘다.
SYNC_TTL = timedelta(minutes=15)


def token_hash(value):
    return hashlib.sha256(value.encode()).hexdigest()


async def set_device_alarms(db, *, member_id, token, alarms):
    """이 회원의 기기(토큰)가 기기 알람으로 울리는 예약을 통째로 바꾼다. 소리 없이 보낼 예약 수를 돌려준다."""
    device = await db.scalar(
        select(MemberDevice)
        .where(
            MemberDevice.fcm_token == token.strip(),
            MemberDevice.member_id == member_id,
        )
        .with_for_update()
    )
    if device is None:
        raise HTTPException(
            status_code=404, detail={"code": "MORNING_CALL_DEVICE_NOT_FOUND"}
        )
    if alarms is None:
        device.morning_call_alarms = None
        return 0
    revisions = {alarm.character_id: alarm.revision for alarm in alarms}
    rows = (
        list(
            await db.scalars(
                select(Schedule).where(
                    Schedule.member_id == member_id,
                    Schedule.character_id.in_(list(revisions)),
                    Schedule.enabled.is_(True),
                )
            )
        )
        if revisions
        else []
    )
    # 서버에 없는 예약·꺼진 예약은 저장하지 않는다. 버전은 앱이 맞춘 값 그대로 둔다 —
    # 지금 서버 버전과 다르면 발송 때 소리 푸시가 간다.
    device.morning_call_alarms = {
        str(row.id): revisions[row.character_id] for row in rows
    }
    return sum(
        1 for row in rows if revisions[row.character_id] == row.revision
    )


def is_quiet(device, schedule, occurrence):
    """이 기기에 이 회차 푸시를 소리 없이 보낼까. 기기 알람이 같은 버전으로 걸려 있을 때만."""
    alarms = device.morning_call_alarms
    if not isinstance(alarms, dict):
        return False
    return (
        alarms.get(str(schedule.id)) == schedule.revision == occurrence.schedule_revision
    )


async def enqueue_sync(db, schedule, now):
    """일정이 바뀌었다. 기기 알람을 쓰는 이 회원의 기기에 동기화 푸시를 예약한다.

    호출자가 commit 한다. 일정 저장과 같은 transaction 이라 저장이 취소되면 함께 사라진다.
    """
    devices = await db.scalars(
        select(MemberDevice).where(
            MemberDevice.member_id == schedule.member_id,
            MemberDevice.morning_call_alarms.is_not(None),
        )
    )
    for device in devices:
        db.add(
            OutboxEvent(
                event_type=SYNC_EVENT_TYPE,
                aggregate_type="morning_call_schedule",
                aggregate_id=schedule.id,
                deduplication_key=(
                    f"morning-call-sync:{schedule.id}:r{schedule.revision}"
                    f":device:{device.id}"
                ),
                payload={
                    "device_id": device.id,
                    "token_hash": token_hash(device.fcm_token),
                    "revision": schedule.revision,
                    "expires_at": (now + SYNC_TTL).isoformat(),
                },
                available_at=now,
            )
        )
