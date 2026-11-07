from app.services.character.chat_svc_http import ChatSvcClients
from sqlalchemy import select, update

from app.api.content_access import require_character
from app.api.schemas.morning_call import MorningCallResponse
from app.models import Character, Member, VideoChatting
from app.models.morning_call import MorningCallOccurrence as Occurrence
from app.models.morning_call import MorningCallSchedule as Schedule
from app.services.character.availability import call_allowed
from app.services.character.errors import CharacterNotFound
from app.services.character.relationship import GIRLFRIEND_STAGE, get_stage
from app.services.character.voice_lookup import resolve_call_voice
from app.services.content_access import ContentAccessDenied
from app.services.conversation.service import start_or_resume_call
from app.services.morning_call.device_alarms import enqueue_sync, set_device_alarms  # noqa: F401
from app.services.morning_call.errors import MorningCallRejected
from app.services.morning_call.timing import database_now, next_fire, utc


def error(code, status=409) -> MorningCallRejected:
    return MorningCallRejected(code, status)


#: `require_eligible` 의 「받을 수 없다」 거절. 자격만 묻는 길(기기 표시·워커)은 이것만 거짓으로 접는다.
INELIGIBLE = (MorningCallRejected, ContentAccessDenied, CharacterNotFound)


async def require_eligible(db, member_id, character_id, *, viewer=None):
    """이 회원이 이 캐릭터의 모닝콜을 받을 수 있는가. 모든 길(목록·저장·울림·받기)이 이 하나를 부른다.

    `viewer` 는 받는 쪽(`app.services.viewer`)이다. 요청 길은 주지 않아 그 요청의 값을 쓰고,
    워커는 보낼 기기마다 `device_viewer` 로 만들어 넘긴다 — 성인 캐릭터·통화 허용이 기기
    플랫폼마다 다르다.
    """
    member = await db.get(Member, member_id, populate_existing=True)
    if member is None or member.status != "active":
        raise error("MORNING_CALL_MEMBER_REQUIRED", 403)
    await db.get(Character, character_id, populate_existing=True)
    character = await require_character(
        db, character_id=character_id, member_id=member_id, viewer=viewer
    )
    if not await call_allowed(db, character_id, viewer=viewer):
        raise error("MORNING_CALL_CHARACTER_UNAVAILABLE")
    if (
        await get_stage(db, member_id=member_id, character_id=character_id)
        < GIRLFRIEND_STAGE
    ):
        raise error("MORNING_CALL_RELATIONSHIP_REQUIRED", 403)
    return character


async def available_on_device(db, row):
    """이 예약이 지금 요청한 기기로 울릴 수 있는가. 꺼졌거나 자격이 없으면 False.

    예약은 계정에 하나지만 받을 수 있는지는 기기 플랫폼마다 다르다(예: 안드로이드에서 건
    성인 캐릭터 예약은 iPhone 으로 울리지 않는다). 앱은 이 값으로 기기 알람을 걸지 정한다.
    """
    if not row.enabled:
        return False
    try:
        await require_eligible(db, row.member_id, row.character_id)
    except INELIGIBLE:
        return False
    return True


async def schedule_response(db, row):
    return MorningCallResponse(
        id=row.id,
        character_id=row.character_id,
        hour=row.minute_of_day // 60,
        minute=row.minute_of_day % 60,
        timezone=row.timezone,
        weekdays=[day for day in range(7) if row.weekdays_mask & (1 << day)],
        enabled=row.enabled,
        revision=row.revision,
        next_fire_at=utc(row.next_fire_at) if row.next_fire_at else None,
        available_on_device=await available_on_device(db, row),
    )


async def list_schedules(db, *, member_id):
    rows = await db.scalars(
        select(Schedule).where(Schedule.member_id == member_id).order_by(Schedule.id)
    )
    return [await schedule_response(db, row) for row in list(rows)]


async def save_schedule(db, *, member_id, character_id, body):
    # 부모 행 잠금으로 최초 동시 PUT도 하나의 예약을 만든다.
    member = await db.scalar(
        select(Member).where(Member.id == member_id).with_for_update()
    )
    if member is None or member.status != "active":
        raise error("MORNING_CALL_MEMBER_REQUIRED", 403)
    if body.enabled:
        await require_eligible(db, member_id, character_id)
    else:
        await require_character(db, character_id=character_id, member_id=member_id)
    row = await db.scalar(
        select(Schedule)
        .where(
            Schedule.member_id == member_id,
            Schedule.character_id == character_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    values = (
        body.hour * 60 + body.minute,
        body.timezone,
        sum(1 << day for day in body.weekdays),
        body.enabled,
    )
    if (
        row is not None
        and (row.minute_of_day, row.timezone, row.weekdays_mask, row.enabled) == values
    ):
        return row
    now = await database_now(db)
    if row is None:
        row = Schedule(member_id=member_id, character_id=character_id, revision=1)
        db.add(row)
    else:
        row.revision += 1
        await cancel_pending(db, row.id)
    row.minute_of_day, row.timezone, row.weekdays_mask, row.enabled = values
    row.next_fire_at = (
        next_fire(
            minute_of_day=values[0],
            timezone_name=values[1],
            weekdays_mask=values[2],
            after=now,
        )
        if row.enabled
        else None
    )
    row.updated_at = now
    await db.flush()
    # 다른 기기의 기기 알람이 옛 일정으로 울리지 않게 다시 맞추라고 알린다(최선 노력).
    await enqueue_sync(db, row, now)
    return row


async def cancel_pending(db, schedule_id):
    await db.execute(
        update(Occurrence)
        .where(
            Occurrence.schedule_id == schedule_id,
            Occurrence.status == "pending",
        )
        .values(status="cancelled")
    )


async def disable_schedule(db, *, member_id, character_id):
    row = await db.scalar(
        select(Schedule)
        .where(
            Schedule.member_id == member_id,
            Schedule.character_id == character_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is not None and row.enabled:
        row.enabled = False
        row.revision += 1
        row.next_fire_at = None
        row.updated_at = await database_now(db)
        await cancel_pending(db, row.id)
        await enqueue_sync(db, row, row.updated_at)


async def owned_occurrence(db, *, occurrence_id, member_id, lock=False):
    schedule_id = await db.scalar(
        select(Occurrence.schedule_id)
        .join(Schedule)
        .where(
            Occurrence.id == occurrence_id,
            Schedule.member_id == member_id,
        )
    )
    if schedule_id is None:
        raise error("MORNING_CALL_NOT_FOUND", 404)
    # 모든 경로의 잠금 순서: schedule → occurrence → outbox.
    query = (
        select(Schedule)
        .where(Schedule.id == schedule_id)
        .execution_options(populate_existing=True)
    )
    schedule = await db.scalar(query.with_for_update() if lock else query)
    query = (
        select(Occurrence)
        .where(Occurrence.id == occurrence_id)
        .execution_options(populate_existing=True)
    )
    occurrence = await db.scalar(query.with_for_update() if lock else query)
    if schedule is None or occurrence is None:
        raise error("MORNING_CALL_NOT_FOUND", 404)
    return schedule, occurrence


def actionable(schedule, occurrence, now):
    return (
        schedule.enabled
        and schedule.revision == occurrence.schedule_revision
        and occurrence.status == "pending"
        and utc(occurrence.scheduled_at) <= now < utc(occurrence.expires_at)
    )


async def accept(chat: ChatSvcClients, db, *, occurrence_id, member_id):
    schedule, occurrence = await owned_occurrence(
        db, occurrence_id=occurrence_id, member_id=member_id
    )
    character_id = schedule.character_id
    character = await require_eligible(db, member_id, character_id)
    if occurrence.status == "accepted":
        return await accepted_call(db, occurrence)
    if not actionable(schedule, occurrence, await database_now(db)):
        raise error("MORNING_CALL_NOT_AVAILABLE")
    if character.chat_enabled:
        # 회원 언어의 Voice 가 없으면 `VoiceLanguageUnavailable`(409)이 그대로 올라간다.
        await resolve_call_voice(db, member_id=member_id, character_id=character_id)
    # 기존 서비스는 원격 생존 확인 전에 commit하므로 그 전에 수락을 기록하지 않는다.
    # 새 통화는 flush만 한다. 반환 후 회차와 같은 transaction에서 확정한다.
    started = await start_or_resume_call(
        chat,
        db, member_id=member_id, character_id=character_id
    )
    schedule, occurrence = await owned_occurrence(
        db, occurrence_id=occurrence_id, member_id=member_id, lock=True
    )
    if occurrence.status == "accepted":
        # 경쟁한 재시도가 추가 통화를 만들었어도 아직 commit 전이므로 취소할 수 있다.
        await db.rollback()
        _, occurrence = await owned_occurrence(
            db, occurrence_id=occurrence_id, member_id=member_id
        )
        return await accepted_call(db, occurrence)
    await require_eligible(db, member_id, character_id)
    if not actionable(schedule, occurrence, await database_now(db)):
        await db.rollback()
        raise error("MORNING_CALL_NOT_AVAILABLE")
    occurrence.status = "accepted"
    occurrence.call_id = started.call.id
    occurrence.resumed = started.resumed
    occurrence.accepted_at = await database_now(db)
    await db.flush()
    return started.call, started.resumed


async def accepted_call(db, occurrence):
    call = (
        await db.get(VideoChatting, occurrence.call_id) if occurrence.call_id else None
    )
    if call is None:
        raise error("MORNING_CALL_SESSION_GONE", 410)
    return call, occurrence.resumed


async def decline(db, *, occurrence_id, member_id):
    schedule, occurrence = await owned_occurrence(
        db, occurrence_id=occurrence_id, member_id=member_id, lock=True
    )
    if occurrence.status == "declined":
        return
    if not actionable(schedule, occurrence, await database_now(db)):
        raise error("MORNING_CALL_NOT_AVAILABLE")
    occurrence.status = "declined"


async def received(db, *, occurrence_id, member_id):
    _, occurrence = await owned_occurrence(
        db, occurrence_id=occurrence_id, member_id=member_id, lock=True
    )
    # 늦은 수신도 사실대로 기록하되 만료·취소 상태를 다시 활성화하지 않는다.
    if occurrence.received_at is None:
        occurrence.received_at = await database_now(db)
