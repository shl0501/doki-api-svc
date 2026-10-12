"""기기 알람(iOS AlarmKit)으로 울리는 기기에는 회차 푸시를 소리 없이, 다른 기기는 그대로."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.api.schemas.morning_call import MorningCallRequest
from app.config import get_settings
from app.models import Member, MemberDevice, OutboxEvent
from app.services.member import push_token
from app.services.morning_call import delivery, service
from app.services.morning_call.device_alarms import SYNC_EVENT_TYPE
from app.services.morning_call.scheduler import EVENT_TYPE
from app.services.morning_call.transport import DeliveryResult
from tests.services.test_morning_call import Sender, due, seed
from tests.services.test_morning_call_transport import invoke
from tests.test_morning_call_api import headers

UTC = timezone.utc


class SyncSender(Sender):
    def __init__(self):
        super().__init__()
        self.syncs = []

    async def send_alarm_sync(self, **payload):
        self.syncs.append(payload)
        return DeliveryResult(accepted=True, retryable=False, code="ACCEPTED")


async def add_android(db, schedule):
    db.add(
        MemberDevice(
            member_id=schedule.member_id, fcm_token="android-0", device_type="android"
        )
    )
    await db.commit()


async def report(client, schedule, token, alarms):
    return await client.put(
        "/api/v1/me/morning-call-alarms",
        json={"token": token, "alarms": alarms},
        headers=headers(schedule.member_id),
    )


async def deliver_all(db_session_factory, sender):
    while await delivery.deliver_one(db_session_factory, get_settings(), sender):
        pass


async def test_reported_device_gets_quiet_push_and_other_devices_keep_sound(
    client, db, db_session_factory
):
    schedule = await seed(db, devices=2)
    await add_android(db, schedule)
    response = await report(
        client,
        schedule,
        "device-0",
        [{"character_id": schedule.character_id, "revision": schedule.revision}],
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"quiet_schedules": 1}
    await due(db)
    sender = Sender()
    await deliver_all(db_session_factory, sender)
    quiet = {payload["token"]: payload["quiet"] for payload in sender.payloads}
    # 알람을 건 iOS 만 조용하다. 같은 회원의 다른 iOS·Android 는 지금처럼 소리 푸시.
    assert quiet == {"device-0": True, "device-1": False, "android-0": False}


async def test_stale_revision_or_no_report_keeps_sound(client, db, db_session_factory):
    schedule = await seed(db, devices=2)
    # device-0: 옛 버전 기준으로 알람을 맞췄다(다른 기기에서 바꾼 뒤 아직 모름).
    db.add(schedule)
    schedule.revision = 2
    await db.commit()
    await report(
        client, schedule, "device-0", [{"character_id": schedule.character_id, "revision": 1}]
    )
    # device-1: 알람 권한 거부 → null.
    await report(client, schedule, "device-1", None)
    await due(db)
    sender = Sender()
    await deliver_all(db_session_factory, sender)
    assert sorted(payload["quiet"] for payload in sender.payloads) == [False, False]


async def test_report_is_scoped_to_own_registered_device(client, db):
    schedule = await seed(db)
    other = Member(status="active")
    db.add(other)
    await db.flush()
    db.add(MemberDevice(member_id=other.id, fcm_token="other-phone", device_type="ios"))
    await db.commit()
    response = await report(
        client, schedule, "other-phone", [{"character_id": schedule.character_id, "revision": 1}]
    )
    assert response.status_code == 404
    device = await db.scalar(select(MemberDevice).where(MemberDevice.fcm_token == "other-phone"))
    assert device.morning_call_alarms is None
    # 서버에 없는 예약은 저장하지 않는다.
    response = await report(client, schedule, "device-0", [{"character_id": 999999, "revision": 1}])
    assert response.json() == {"quiet_schedules": 0}


async def test_owner_change_clears_alarm_report(client, db, db_session_factory):
    schedule = await seed(db)
    await report(
        client, schedule, "device-0", [{"character_id": schedule.character_id, "revision": 1}]
    )
    other = Member(status="active")
    db.add(other)
    await db.commit()
    await push_token.register(db, member_id=other.id, token="device-0", device_type="ios")
    device = await db.scalar(select(MemberDevice))
    assert device.morning_call_alarms is None
    # 같은 주인이 다시 등록하면(앱 실행마다) 표시는 유지된다.
    await push_token.register(db, member_id=other.id, token="device-0", device_type="ios")
    device.morning_call_alarms = {"1": 1}
    await db.commit()
    await push_token.register(db, member_id=other.id, token="device-0", device_type="ios")
    await db.refresh(device)
    assert device.morning_call_alarms == {"1": 1}


async def test_schedule_change_sends_sync_only_to_alarm_devices(
    client, db, db_session_factory
):
    schedule = await seed(db, devices=2, due_seconds=-3600)
    await add_android(db, schedule)
    await report(client, schedule, "device-0", [])
    await service.save_schedule(
        db,
        member_id=schedule.member_id,
        character_id=schedule.character_id,
        body=MorningCallRequest(hour=8, minute=0, timezone="Asia/Seoul", weekdays=[0, 1]),
    )
    await db.commit()
    events = list(await db.scalars(select(OutboxEvent)))
    assert [event.event_type for event in events] == [SYNC_EVENT_TYPE]
    sender = SyncSender()
    await deliver_all(db_session_factory, sender)
    assert [payload["token"] for payload in sender.syncs] == ["device-0"]
    assert sender.payloads == []
    # 같은 값으로 다시 저장하면 버전이 그대로라 동기화 푸시도 없다.
    await service.save_schedule(
        db,
        member_id=schedule.member_id,
        character_id=schedule.character_id,
        body=MorningCallRequest(hour=8, minute=0, timezone="Asia/Seoul", weekdays=[0, 1]),
    )
    await db.commit()
    assert len(list(await db.scalars(select(OutboxEvent)))) == 1
    # 해지도 알린다.
    await service.disable_schedule(
        db, member_id=schedule.member_id, character_id=schedule.character_id
    )
    await db.commit()
    await deliver_all(db_session_factory, sender)
    assert len(sender.syncs) == 2


async def test_superseded_sync_is_dropped(client, db, db_session_factory):
    schedule = await seed(db, due_seconds=-3600)
    await report(client, schedule, "device-0", [])
    for hour in (8, 9):
        await service.save_schedule(
            db,
            member_id=schedule.member_id,
            character_id=schedule.character_id,
            body=MorningCallRequest(hour=hour, minute=0, timezone="Asia/Seoul", weekdays=[0]),
        )
        await db.commit()
    sender = SyncSender()
    await deliver_all(db_session_factory, sender)
    assert len(sender.syncs) == 1
    db.expire_all()
    statuses = sorted(
        (event.last_error or "", event.status) for event in await db.scalars(select(OutboxEvent))
    )
    assert statuses == [("", "SENT"), ("SUPERSEDED", "DEAD")]


async def test_device_without_alarm_report_gets_no_sync(db):
    schedule = await seed(db, due_seconds=-3600)
    await service.disable_schedule(
        db, member_id=schedule.member_id, character_id=schedule.character_id
    )
    await db.commit()
    assert list(await db.scalars(select(OutboxEvent))) == []


async def test_morning_call_jobs_still_claimed_by_type(db):
    await seed(db)
    await due(db)
    claim = await delivery.claim_due(db, get_settings())
    assert claim.event_type == EVENT_TYPE


async def test_default_apns_payload_keeps_sound(monkeypatch):
    result, requests = await invoke(monkeypatch)
    message = requests[0]["message"]
    aps = message["apns"]["payload"]["aps"]
    assert aps["sound"] == "default"
    assert "interruption-level" not in aps
    assert "device_alarm" not in message["data"]


async def test_quiet_apns_payload_has_no_sound(monkeypatch):
    result, requests = await invoke(monkeypatch, quiet=True)
    message = requests[0]["message"]
    aps = message["apns"]["payload"]["aps"]
    assert "sound" not in aps
    assert aps["interruption-level"] == "passive"
    assert aps["alert"]["title"] == "유나"
    assert message["data"]["device_alarm"] == "1"
    # Android 쪽 메시지는 그대로다.
    assert message["android"]["priority"] == "high"
    assert "notification" not in message["android"]


async def test_alarm_sync_payload_is_background_only(monkeypatch):
    import httpx

    from app.services.member import push_send
    from app.services.morning_call.transport import FCMSender

    requests = []

    async def token(creds):
        return "test-access"

    def handle(request):
        import json

        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"name": "projects/test/messages/2"})

    client_type = httpx.AsyncClient
    monkeypatch.setattr(push_send, "_credentials", lambda: (object(), "test"))
    monkeypatch.setattr(push_send, "_access_token", token)
    monkeypatch.setattr(
        "app.services.morning_call.transport.httpx.AsyncClient",
        lambda **kwargs: client_type(transport=httpx.MockTransport(handle), **kwargs),
    )
    sender = FCMSender(get_settings())
    result = await sender.send_alarm_sync(
        token="device-token", expires_at=datetime.now(UTC) + timedelta(minutes=10)
    )
    await sender.aclose()
    assert result.accepted
    message = requests[0]["message"]
    assert "notification" not in message
    assert message["data"] == {"type": "morning_call_sync"}
    assert message["apns"]["payload"] == {"aps": {"content-available": 1}}
    assert message["apns"]["headers"]["apns-push-type"] == "background"
    assert message["apns"]["headers"]["apns-priority"] == "5"
