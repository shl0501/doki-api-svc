from datetime import datetime, timedelta, timezone

import pytest
from app.errors import DomainError
from sqlalchemy import func, select

from app.api.schemas.morning_call import MorningCallRequest
from app.config import get_settings
from app.models import (
    Character,
    Member,
    MemberCharacter,
    MemberDevice,
    OutboxEvent,
    VideoChatting,
)
from app.models.morning_call import MorningCallOccurrence as Occurrence
from app.models.morning_call import MorningCallSchedule as Schedule
from app.services.morning_call import delivery, scheduler, service
from app.services.morning_call.timing import next_fire, utc
from app.services.morning_call.transport import DeliveryResult
from tests.chat_clients import make_chat

UTC = timezone.utc


async def seed(db, *, devices=1, due_seconds=1):
    member = Member(status="active")
    character = Character(
        name="유나", call_enabled=True, chat_enabled=False, audience_rating="ALL"
    )
    db.add_all([member, character])
    await db.flush()
    db.add(
        MemberCharacter(
            member_id=member.id, character_id=character.id, cleared_stage_count=3
        )
    )
    for number in range(devices):
        db.add(
            MemberDevice(
                member_id=member.id, fcm_token=f"device-{number}", device_type="ios"
            )
        )
    schedule = Schedule(
        member_id=member.id,
        character_id=character.id,
        minute_of_day=450,
        timezone="Asia/Seoul",
        weekdays_mask=127,
        enabled=True,
        revision=1,
        next_fire_at=datetime.now(UTC) - timedelta(seconds=due_seconds),
    )
    db.add(schedule)
    await db.commit()
    return schedule


async def due(db):
    count = await scheduler.schedule_due(db, get_settings())
    await db.commit()
    return count


class Sender:
    def __init__(self, results=None):
        self.payloads = []
        self.results = list(results or [])

    async def send(self, **payload):
        self.payloads.append(payload)
        return (
            self.results.pop(0)
            if self.results
            else DeliveryResult(
                accepted=True,
                retryable=False,
                code="ACCEPTED",
                message_id="fcm-message",
            )
        )


@pytest.mark.parametrize(
    "after,mask,expected",
    [
        ("2026-09-27T21:00:00+00:00", 31, "2026-09-27T22:30:00+00:00"),
        ("2026-09-25T22:30:00+00:00", 31, "2026-09-27T22:30:00+00:00"),
        ("2026-09-27T22:30:00+00:00", 127, "2026-09-28T22:30:00+00:00"),
    ],
)
def test_next_fire_in_user_timezone(after, mask, expected):
    assert next_fire(
        minute_of_day=450,
        timezone_name="Asia/Seoul",
        weekdays_mask=mask,
        after=datetime.fromisoformat(after),
    ) == datetime.fromisoformat(expected)


def test_dst_gap_skips_day_and_fold_runs_only_first_instant():
    assert next_fire(
        minute_of_day=150,
        timezone_name="America/New_York",
        weekdays_mask=127,
        after=datetime(2026, 3, 8, 0, tzinfo=UTC),
    ) == datetime(2026, 3, 9, 6, 30, tzinfo=UTC)
    assert next_fire(
        minute_of_day=90,
        timezone_name="America/New_York",
        weekdays_mask=127,
        after=datetime(2026, 11, 1, 0, tzinfo=UTC),
    ) == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
    assert next_fire(
        minute_of_day=90,
        timezone_name="America/New_York",
        weekdays_mask=127,
        after=datetime(2026, 11, 1, 5, 45, tzinfo=UTC),
    ) == datetime(2026, 11, 2, 6, 30, tzinfo=UTC)


async def test_scheduler_atomically_records_occurrence_device_jobs_and_next_time(db):
    schedule = await seed(db, devices=2)
    previous = schedule.next_fire_at
    assert await due(db) == 1
    assert await due(db) == 0
    assert await db.scalar(select(func.count()).select_from(Occurrence)) == 1
    events = list(await db.scalars(select(OutboxEvent)))
    assert len(events) == 2
    assert all("device-" not in str(event.payload) for event in events)
    await db.refresh(schedule)
    assert utc(schedule.next_fire_at) > utc(previous)


async def test_scheduler_rollback_leaves_reservation_due(db):
    schedule = await seed(db)
    previous = schedule.next_fire_at
    schedule_id = schedule.id
    await scheduler.schedule_due(db, get_settings())
    await db.rollback()
    assert await db.scalar(select(func.count()).select_from(Occurrence)) == 0
    assert await db.scalar(select(func.count()).select_from(OutboxEvent)) == 0
    assert utc((await db.get(Schedule, schedule_id)).next_fire_at) == utc(previous)
    assert await due(db) == 1


@pytest.mark.parametrize(
    "seconds,devices,state", [(86400 * 10, 1, "expired"), (1, 0, "no_devices")]
)
async def test_old_or_unreachable_calls_do_not_enqueue(db, seconds, devices, state):
    schedule = await seed(db, devices=devices, due_seconds=seconds)
    await due(db)
    assert (await db.scalar(select(Occurrence))).status == state
    assert await db.scalar(select(func.count()).select_from(OutboxEvent)) == 0
    await db.refresh(schedule)
    assert utc(schedule.next_fire_at) > datetime.now(UTC)


async def test_one_device_failure_does_not_resend_successful_device(
    db, db_session_factory
):
    await seed(db, devices=2)
    await due(db)
    sender = Sender(
        [DeliveryResult(accepted=True, code="ACCEPTED"), DeliveryResult(code="RETRY")]
    )
    for _ in range(2):
        assert await delivery.deliver_one(db_session_factory, get_settings(), sender)
    db.expire_all()
    rows = list(await db.scalars(select(OutboxEvent).order_by(OutboxEvent.id)))
    assert [row.status for row in rows] == ["SENT", "PENDING"]
    rows[1].available_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    await delivery.deliver_one(db_session_factory, get_settings(), sender)
    assert [payload["token"] for payload in sender.payloads] == [
        "device-0",
        "device-1",
        "device-1",
    ]


async def test_expired_lease_is_recovered_and_old_result_is_rejected(db):
    await seed(db)
    await due(db)
    settings = get_settings()
    first = await delivery.claim_due(db, settings)
    await db.commit()
    assert await delivery.claim_due(db, settings) is None
    row = await db.get(OutboxEvent, first.id)
    row.locked_until = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    second = await delivery.claim_due(db, settings)
    await db.commit()
    assert first.token != second.token
    assert not await delivery.finish(db, first, DeliveryResult(accepted=True), settings)
    assert await delivery.finish(db, second, DeliveryResult(accepted=True), settings)


@pytest.mark.parametrize(
    "action",
    ["disable", "edit", "logout", "owner", "token", "stage", "adult", "expire"],
)
async def test_queued_jobs_recheck_current_state_before_sending(
    db, db_session_factory, action
):
    schedule = await seed(db)
    await due(db)
    if action == "disable":
        await service.disable_schedule(
            db, member_id=schedule.member_id, character_id=schedule.character_id
        )
    elif action == "edit":
        await service.save_schedule(
            db,
            member_id=schedule.member_id,
            character_id=schedule.character_id,
            body=MorningCallRequest(
                hour=8, minute=0, timezone="Asia/Seoul", weekdays=[0, 1, 2, 3, 4]
            ),
        )
    elif action == "logout":
        await db.delete(await db.scalar(select(MemberDevice)))
    elif action == "owner":
        other = Member(status="active")
        db.add(other)
        await db.flush()
        (await db.scalar(select(MemberDevice))).member_id = other.id
    elif action == "token":
        (await db.scalar(select(MemberDevice))).fcm_token = "replaced"
    elif action == "stage":
        (await db.scalar(select(MemberCharacter))).cleared_stage_count = 0
    elif action == "adult":
        (await db.get(Character, schedule.character_id)).audience_rating = "ADULT"
    elif action == "expire":
        occurrence = await db.scalar(select(Occurrence))
        occurrence.scheduled_at = datetime.now(UTC) - timedelta(minutes=5)
        occurrence.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await db.commit()
    sender = Sender()
    assert await delivery.deliver_one(db_session_factory, get_settings(), sender)
    assert sender.payloads == []


async def test_accept_retry_keeps_same_call_even_after_it_ends(db):
    schedule = await seed(db)
    await due(db)
    occurrence = await db.scalar(select(Occurrence))
    call, _ = await service.accept(
        make_chat(),
        db, occurrence_id=occurrence.id, member_id=schedule.member_id
    )
    await db.commit()
    call.status = "ended"
    await db.commit()
    again, _ = await service.accept(
        make_chat(),
        db, occurrence_id=occurrence.id, member_id=schedule.member_id
    )
    assert again.id == call.id
    assert again.status == "ended"
    assert await db.scalar(select(func.count()).select_from(VideoChatting)) == 1


async def test_accept_cancel_race_rolls_back_new_call(db, monkeypatch):
    schedule = await seed(db)
    await due(db)
    occurrence = await db.scalar(select(Occurrence))
    original = service.start_or_resume_call

    async def cancelled_during_start(*args, **kwargs):
        result = await original(*args, **kwargs)
        occurrence.status = "cancelled"
        await db.flush()
        return result

    monkeypatch.setattr(service, "start_or_resume_call", cancelled_during_start)
    with pytest.raises(DomainError) as exc:
        await service.accept(
            make_chat(),
            db, occurrence_id=occurrence.id, member_id=schedule.member_id
        )
    assert exc.value.status_code == 409
    assert await db.scalar(select(func.count()).select_from(VideoChatting)) == 0


async def test_decline_is_idempotent_and_prevents_accept(db):
    schedule = await seed(db)
    await due(db)
    occurrence = await db.scalar(select(Occurrence))
    for _ in range(2):
        await service.decline(
            db, occurrence_id=occurrence.id, member_id=schedule.member_id
        )
        await db.commit()
    with pytest.raises(DomainError):
        await service.accept(
            make_chat(),
            db, occurrence_id=occurrence.id, member_id=schedule.member_id
        )


async def test_retry_limit_and_provider_delay_are_respected(db, monkeypatch):
    await seed(db)
    await due(db)
    settings = get_settings()
    monkeypatch.setattr(settings, "morning_call_max_attempts", 2)
    first = await delivery.claim_due(db, settings)
    await db.commit()
    now = datetime.now(UTC)
    await delivery.finish(
        db, first, DeliveryResult(code="RATE_LIMIT", retry_after_seconds=20), settings
    )
    await db.commit()
    row = await db.get(OutboxEvent, first.id)
    # 받을 수 있는 시간이 30초라 사업자 지연(20초)이 그 안에 들어간다.
    assert utc(row.available_at) >= now + timedelta(seconds=20)
    row.available_at = now - timedelta(seconds=1)
    await db.commit()
    second = await delivery.claim_due(db, settings)
    await db.commit()
    await delivery.finish(db, second, DeliveryResult(code="RATE_LIMIT"), settings)
    await db.commit()
    assert (await db.get(OutboxEvent, first.id)).status == "DEAD"
    assert await delivery.claim_due(db, settings) is None


async def test_unregistered_result_does_not_delete_transferred_token(db):
    await seed(db)
    await due(db)
    settings = get_settings()
    claim = await delivery.claim_due(db, settings)
    await db.commit()
    assert await delivery.prepare(db, claim, settings) is not None
    await db.commit()
    other = Member(status="active")
    db.add(other)
    await db.flush()
    device = await db.scalar(select(MemberDevice))
    device.member_id = other.id
    await db.commit()
    await delivery.finish(
        db,
        claim,
        DeliveryResult(retryable=False, code="UNREGISTERED", invalid_token=True),
        settings,
    )
    await db.commit()
    assert (await db.get(MemberDevice, device.id)).member_id == other.id


async def test_successful_push_does_not_imply_acceptance_or_prevent_expiry(
    db, db_session_factory
):
    await seed(db)
    await due(db)
    await delivery.deliver_one(db_session_factory, get_settings(), Sender())
    db.expire_all()
    occurrence = await db.scalar(select(Occurrence))
    assert occurrence.status == "pending"
    assert occurrence.call_id is None
    assert occurrence.received_at is None
    occurrence.scheduled_at = datetime.now(UTC) - timedelta(minutes=5)
    occurrence.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await db.commit()
    await due(db)
    await db.refresh(occurrence)
    assert occurrence.status == "expired"


async def test_delivery_releases_database_budget_before_external_send(
    db, db_session_factory, monkeypatch
):
    from app.services.common import db_work_budget

    budget = db_work_budget.DbWorkBudget(background=1)
    monkeypatch.setattr(db_work_budget, "_budget", budget)
    await seed(db)
    await due(db)
    sessions = []

    def factory():
        assert budget.active == 1
        session = db_session_factory()
        sessions.append(session)
        return session

    class BudgetCheckingSender:
        async def send(self, **payload):
            assert budget.active == 0
            assert all(not session.in_transaction() for session in sessions)
            return DeliveryResult(accepted=True, code="ACCEPTED")

    assert await delivery.deliver_one(factory, get_settings(), BudgetCheckingSender())
    assert len(sessions) == 3
    assert budget.active == budget.waiting == 0
    assert await db.scalar(select(OutboxEvent.status)) == "SENT"
