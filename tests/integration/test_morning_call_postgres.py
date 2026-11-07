import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from app.errors import DomainError
from sqlalchemy import func, select

from app.api.schemas.morning_call import MorningCallRequest
from app.config import get_settings
from app.models import (
    Character,
    MemberCharacter,
    MemberDevice,
    OutboxEvent,
    VideoChatting,
)
from app.models.morning_call import MorningCallOccurrence as Occurrence
from app.models.morning_call import MorningCallSchedule as Schedule
from app.services.morning_call import delivery, scheduler, service
from tests.integration.test_call_finalization_postgres import pg_factory as pg_factory
from tests.services.test_morning_call import seed
from tests.chat_clients import make_chat


async def test_concurrent_schedulers_create_one_occurrence(pg_factory):
    async with pg_factory() as db:
        await seed(db, devices=2)
    barrier = asyncio.Barrier(4)

    async def run():
        async with pg_factory() as db:
            await barrier.wait()
            count = await scheduler.schedule_due(db, get_settings())
            await db.commit()
            return count

    assert sum(await asyncio.gather(*(run() for _ in range(4)))) == 1
    async with pg_factory() as db:
        assert await db.scalar(select(func.count()).select_from(Occurrence)) == 1
        assert await db.scalar(select(func.count()).select_from(OutboxEvent)) == 2


async def test_workers_skip_locked_and_never_claim_live_lease(pg_factory):
    settings = get_settings()
    async with pg_factory() as db:
        await seed(db, devices=2)
        await scheduler.schedule_due(db, settings)
        await db.commit()
    async with pg_factory() as first:
        one = await delivery.claim_due(first, settings)
        async with pg_factory() as second:
            two = await asyncio.wait_for(
                delivery.claim_due(second, settings), timeout=2
            )
            assert one.id != two.id
            await second.commit()
        await first.commit()
    async with pg_factory() as db:
        assert await delivery.claim_due(db, settings) is None
        row = await db.get(OutboxEvent, one.id)
        row.locked_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        await db.commit()
        recovered = await delivery.claim_due(db, settings)
        assert recovered.id == one.id
        assert recovered.token != one.token


async def test_simultaneous_accepts_bind_one_call(pg_factory):
    async with pg_factory() as db:
        schedule = await seed(db)
        member_id = schedule.member_id
        await scheduler.schedule_due(db, get_settings())
        await db.commit()
        occurrence_id = await db.scalar(select(Occurrence.id))
    barrier = asyncio.Barrier(4)

    async def run():
        async with pg_factory() as db:
            await barrier.wait()
            call, _ = await service.accept(
                make_chat(),
                db, occurrence_id=occurrence_id, member_id=member_id
            )
            call_id = call.id
            await db.commit()
            return call_id

    ids = await asyncio.wait_for(asyncio.gather(*(run() for _ in range(4))), timeout=10)
    assert len(set(ids)) == 1
    async with pg_factory() as db:
        assert await db.scalar(select(func.count()).select_from(VideoChatting)) == 1


async def test_simultaneous_first_puts_create_one_schedule(pg_factory):
    async with pg_factory() as db:
        row = await seed(db)
        member_id, character_id = row.member_id, row.character_id
        await db.delete(row)
        await db.commit()
    barrier = asyncio.Barrier(4)

    async def run():
        async with pg_factory() as db:
            await barrier.wait()
            row = await service.save_schedule(
                db,
                member_id=member_id,
                character_id=character_id,
                body=MorningCallRequest(
                    hour=7, minute=0, timezone="Asia/Seoul", weekdays=[0, 1, 2, 3, 4]
                ),
            )
            row_id = row.id
            await db.commit()
            return row_id

    assert len(set(await asyncio.gather(*(run() for _ in range(4))))) == 1
    async with pg_factory() as db:
        assert await db.scalar(select(func.count()).select_from(Schedule)) == 1


@pytest.mark.parametrize("cancel", [False, True])
async def test_accept_rechecks_after_existing_call_releases_transaction(
    pg_factory, monkeypatch, cancel
):
    from app.services.character import chat_svc
    from tests.services.test_call_finalization import seed as seed_call

    async with pg_factory() as db:
        _, identity, call = await seed_call(db)
        call_id = call.id
        character = await db.get(Character, identity.character_id)
        character.call_enabled = True
        character.chat_enabled = False
        (await db.scalar(select(MemberCharacter))).cleared_stage_count = 3
        db.add(
            MemberDevice(
                member_id=identity.member_id, fcm_token="test-token", device_type="ios"
            )
        )
        db.add(
            Schedule(
                member_id=identity.member_id,
                character_id=identity.character_id,
                minute_of_day=450,
                timezone="Asia/Seoul",
                weekdays_mask=127,
                enabled=True,
                revision=1,
                next_fire_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            )
        )
        await db.commit()
        await scheduler.schedule_due(db, get_settings())
        await db.commit()
        occurrence_id = await db.scalar(select(Occurrence.id))

    async def remote(*args):
        if cancel:
            async with pg_factory() as other:
                await service.disable_schedule(
                    other,
                    member_id=identity.member_id,
                    character_id=identity.character_id,
                )
                await other.commit()
        return chat_svc.RunLiveness("active", turns_used=2)

    monkeypatch.setattr(chat_svc, "run_liveness", remote)
    async with pg_factory() as db:
        if cancel:
            with pytest.raises(DomainError) as exc:
                await service.accept(
                    make_chat(),
                    db, occurrence_id=occurrence_id, member_id=identity.member_id
                )
            assert exc.value.status_code == 409
        else:
            accepted, resumed = await service.accept(
                make_chat(),
                db, occurrence_id=occurrence_id, member_id=identity.member_id
            )
            assert accepted.id == call_id
            assert resumed is True
            await db.commit()
    async with pg_factory() as db:
        occurrence = await db.get(Occurrence, occurrence_id)
        assert occurrence.status == ("cancelled" if cancel else "accepted")
        assert await db.scalar(select(func.count()).select_from(VideoChatting)) == 1


async def test_device_alarm_report_round_trips_jsonb(pg_factory):
    """JSONB 에서 NULL(알람 안 씀)과 {}(알람 쓰나 걸린 것 없음)이 구분돼야 한다."""
    from app.api.schemas.morning_call import DeviceAlarm
    from app.services.morning_call.device_alarms import SYNC_EVENT_TYPE

    async with pg_factory() as db:
        schedule = await seed(db, devices=3)
        await service.set_device_alarms(
            db,
            member_id=schedule.member_id,
            token="device-0",
            alarms=[DeviceAlarm(character_id=schedule.character_id, revision=1)],
        )
        await service.set_device_alarms(
            db, member_id=schedule.member_id, token="device-1", alarms=[]
        )
        await db.commit()
        await scheduler.schedule_due(db, get_settings())
        await db.commit()
    quiet = {}
    async with pg_factory() as db:
        while claim := await delivery.claim_due(db, get_settings()):
            await db.commit()
            payload = await delivery.prepare(db, claim, get_settings())
            await db.commit()
            quiet[payload["token"]] = payload["quiet"]
    assert quiet == {"device-0": True, "device-1": False, "device-2": False}
    async with pg_factory() as db:
        await service.disable_schedule(
            db, member_id=schedule.member_id, character_id=schedule.character_id
        )
        await db.commit()
        rows = list(
            await db.scalars(
                select(OutboxEvent).where(OutboxEvent.event_type == SYNC_EVENT_TYPE)
            )
        )
        devices = {
            device.id: device.fcm_token for device in await db.scalars(select(MemberDevice))
        }
        assert sorted(devices[row.payload["device_id"]] for row in rows) == [
            "device-0",
            "device-1",
        ]
