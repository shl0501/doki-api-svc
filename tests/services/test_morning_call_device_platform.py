"""모닝콜 자격을 기기마다 그 기기의 플랫폼으로 본다(2026-10-29).

예약은 계정에 하나지만 받을 수 있는지는 기기 플랫폼마다 다르다. 워커는 요청 문맥이 없으므로
기기 행의 `device_type` 과 계정의 성인 확인 국가로 보는 쪽을 만들어 같은 자격 함수에 넘긴다.
"""

from datetime import date, datetime, timezone

from sqlalchemy import func, select

from app.models import Character, Member, MemberDevice, OutboxEvent
from app.models.member.member_identity import MemberIdentity
from app.models.morning_call import MorningCallOccurrence as Occurrence
from app.services.auth.jwt_tokens import create_access_token
from app.services.morning_call import delivery
from app.config import get_settings
from tests.app_settings_seed import set_app_setting
from tests.services.test_morning_call import Sender, due, seed

ANDROID = {"X-Client-Platform": "android"}
IOS = {"X-Client-Platform": "ios"}
BODY = {"hour": 7, "minute": 30, "timezone": "Asia/Seoul", "weekdays": [0, 1, 2, 3, 4]}


async def make_adult(db, schedule):
    (await db.get(Character, schedule.character_id)).audience_rating = "ADULT"
    db.add(
        MemberIdentity(
            member_id=schedule.member_id,
            identity_verification_id=f"iv-{schedule.member_id}",
            birth_date=date(1995, 1, 1),
            verified_at=datetime.now(timezone.utc),
        )
    )
    await db.commit()


async def set_platforms(db, schedule, *platforms):
    devices = list(
        await db.scalars(
            select(MemberDevice)
            .where(MemberDevice.member_id == schedule.member_id)
            .order_by(MemberDevice.id)
        )
    )
    for device, platform in zip(devices, platforms, strict=True):
        device.device_type = platform
    await db.commit()
    return devices


async def queued_device_ids(db):
    return sorted(
        event.payload["device_id"] for event in await db.scalars(select(OutboxEvent))
    )


async def test_adult_character_rings_only_on_devices_whose_platform_allows_it(
    db, db_session_factory
):
    schedule = await seed(db, devices=2)
    await make_adult(db, schedule)
    android, ios = await set_platforms(db, schedule, "android", "ios")
    await set_app_setting(db, "android.adult_content_enabled", "true")
    await db.commit()

    await due(db)
    occurrence = await db.scalar(select(Occurrence))
    assert occurrence.status == "pending"
    assert await queued_device_ids(db) == [android.id]

    sender = Sender()
    assert await delivery.deliver_one(db_session_factory, get_settings(), sender)
    assert [payload["token"] for payload in sender.payloads] == [android.fcm_token]


async def test_adult_character_is_cancelled_when_no_device_platform_allows_it(db):
    schedule = await seed(db, devices=2)
    await make_adult(db, schedule)
    await set_platforms(db, schedule, "android", "ios")
    # 스위치가 꺼진 안드로이드도 iOS 와 같이 성인 캐릭터를 받지 않는다.

    await due(db)
    assert (await db.scalar(select(Occurrence))).status == "cancelled"
    assert await db.scalar(select(func.count()).select_from(OutboxEvent)) == 0


async def test_device_without_known_platform_does_not_get_adult_character(db):
    schedule = await seed(db, devices=1)
    await make_adult(db, schedule)
    await set_platforms(db, schedule, None)
    await set_app_setting(db, "android.adult_content_enabled", "true")
    await db.commit()

    await due(db)
    assert (await db.scalar(select(Occurrence))).status == "cancelled"


async def test_overseas_self_declared_account_rings_with_its_declared_country(db):
    schedule = await seed(db, devices=1)
    (await db.get(Character, schedule.character_id)).audience_rating = "ADULT"
    member = await db.get(Member, schedule.member_id)
    member.birth_date = date(1995, 1, 1)
    member.adult_self_declared_at = datetime.now(timezone.utc)
    member.adult_self_declared_country = "JP"
    (device,) = await set_platforms(db, schedule, "android")
    await set_app_setting(db, "android.adult_content_enabled", "true")
    await db.commit()

    await due(db)
    assert (await db.scalar(select(Occurrence))).status == "pending"
    assert await queued_device_ids(db) == [device.id]


async def test_platform_lost_before_send_closes_only_that_device_job(
    db, db_session_factory
):
    schedule = await seed(db, devices=1)
    await make_adult(db, schedule)
    await set_platforms(db, schedule, "android")
    await set_app_setting(db, "android.adult_content_enabled", "true")
    await db.commit()
    await due(db)

    await set_app_setting(db, "android.adult_content_enabled", "false")
    await db.commit()
    sender = Sender()
    assert await delivery.deliver_one(db_session_factory, get_settings(), sender)
    assert sender.payloads == []
    job = await db.scalar(select(OutboxEvent))
    await db.refresh(job)
    assert (job.status, job.last_error) == ("DEAD", "NOT_ELIGIBLE")
    occurrence = await db.scalar(select(Occurrence))
    await db.refresh(occurrence)
    assert occurrence.status == "pending"


async def test_chat_ready_character_follows_the_same_call_rule_as_regular_calls(db):
    """일반 통화와 같은 `call_allowed`: 스위치 켜진 안드로이드는 대화가 켜진 캐릭터도 통화할 수 있다."""
    schedule = await seed(db, devices=2)
    character = await db.get(Character, schedule.character_id)
    character.call_enabled = False
    character.chat_enabled = True
    android, _ = await set_platforms(db, schedule, "android", "ios")
    await db.commit()

    await due(db)
    assert await queued_device_ids(db) == [android.id]


async def test_list_tells_each_device_whether_it_can_receive_the_schedule(client, db):
    schedule = await seed(db, devices=0)
    await make_adult(db, schedule)
    await set_app_setting(db, "android.adult_content_enabled", "true")
    await db.commit()
    auth = {"Authorization": f"Bearer {create_access_token(schedule.member_id)}"}
    url = f"/api/v1/characters/{schedule.character_id}/morning-call"

    saved = await client.put(url, json=BODY, headers={**auth, **ANDROID})
    assert saved.status_code == 200, saved.text
    assert saved.json()["available_on_device"] is True
    assert (await client.put(url, json=BODY, headers={**auth, **IOS})).status_code == 403

    def available(response):
        return [row["available_on_device"] for row in response.json()["schedules"]]

    listing = "/api/v1/me/morning-calls"
    assert available(await client.get(listing, headers={**auth, **ANDROID})) == [True]
    assert available(await client.get(listing, headers={**auth, **IOS})) == [False]
