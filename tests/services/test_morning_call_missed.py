"""받지 못한 모닝콜 → 부재중 알림."""

import json
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select

from app.config import get_settings
from app.models import OutboxEvent
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.member.member import Member
from app.models.morning_call import MorningCallOccurrence as Occurrence
from app.services.morning_call import delivery
from app.services.morning_call.missed import MISSED_EVENT_TYPE
from app.services.morning_call.transport import DeliveryResult
from tests.services.test_morning_call import Sender, due, seed

UTC = timezone.utc


class MissedSender(Sender):
    def __init__(self):
        super().__init__()
        self.missed = []

    async def send_missed(self, **payload):
        self.missed.append(payload)
        return DeliveryResult(
            accepted=True, retryable=False, code="ACCEPTED", message_id="fcm-missed"
        )


async def expire(db):
    occurrence = await db.scalar(select(Occurrence))
    occurrence.scheduled_at = datetime.now(UTC) - timedelta(minutes=2)
    occurrence.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    await db.commit()
    await due(db)
    await db.refresh(occurrence)
    return occurrence


def test_ring_window_is_thirty_seconds():
    assert get_settings().morning_call_expiry_seconds == 30


async def test_unanswered_call_sends_missed_to_rung_devices(db, db_session_factory):
    await seed(db, devices=2)
    await due(db)
    sender = MissedSender()
    # 두 기기 중 하나만 울렸다(접수됐다).
    assert await delivery.deliver_one(db_session_factory, get_settings(), sender)
    assert len(sender.payloads) == 1
    rung_token = sender.payloads[0]["token"]

    occurrence = await expire(db)
    assert occurrence.status == "expired"
    missed = list(
        await db.scalars(
            select(OutboxEvent).where(OutboxEvent.event_type == MISSED_EVENT_TYPE)
        )
    )
    assert len(missed) == 1

    while await delivery.deliver_one(db_session_factory, get_settings(), sender):
        pass
    assert len(sender.missed) == 1
    payload = sender.missed[0]
    assert payload["token"] == rung_token
    assert payload["title"] == "부재중 모닝콜 · 유나"
    assert payload["data"]["type"] == "morning_call_missed"
    assert payload["data"]["occurrence_id"] == str(occurrence.id)
    assert payload["data"]["title"] == payload["title"]
    db.expire_all()
    status = await db.scalar(
        select(OutboxEvent.status).where(OutboxEvent.event_type == MISSED_EVENT_TYPE)
    )
    assert status == "SENT"


async def test_account_language_localizes_ring_and_missed_notifications(db, db_session_factory):
    schedule = await seed(db)
    member = await db.get(Member, schedule.member_id)
    member.preferred_locale = "hi-IN"
    db.add(CharacterProfileCard(
        character_id=schedule.character_id, locale="hi", name="यूना"
    ))
    await db.commit()
    await due(db)
    sender = MissedSender()
    assert await delivery.deliver_one(db_session_factory, get_settings(), sender)
    assert sender.payloads[0]["title"] == "यूना"
    assert sender.payloads[0]["body"] == "सुप्रभात! उठने का समय हो गया है।"

    await expire(db)
    while await delivery.deliver_one(db_session_factory, get_settings(), sender):
        pass
    assert sender.missed[0]["title"] == "छूटी हुई मॉर्निंग कॉल · यूना"
    assert sender.missed[0]["body"] == "आपकी मॉर्निंग कॉल छूट गई।"
    assert sender.missed[0]["data"]["title"] == sender.missed[0]["title"]


async def test_answered_call_sends_no_missed(client, db, db_session_factory):
    from tests.test_morning_call_api import headers

    schedule = await seed(db)
    await due(db)
    sender = MissedSender()
    await delivery.deliver_one(db_session_factory, get_settings(), sender)
    occurrence_id = sender.payloads[0]["data"]["occurrence_id"]
    accepted = await client.post(
        f"/api/v1/morning-calls/{occurrence_id}/accept",
        headers=headers(schedule.member_id),
    )
    assert accepted.status_code == 200, accepted.text

    occurrence = await expire(db)
    assert occurrence.status == "accepted"
    assert not list(
        await db.scalars(
            select(OutboxEvent).where(OutboxEvent.event_type == MISSED_EVENT_TYPE)
        )
    )


async def test_never_rung_sends_no_missed(db):
    await seed(db)
    await due(db)
    occurrence = await expire(db)
    assert occurrence.status == "expired"
    assert not list(
        await db.scalars(
            select(OutboxEvent).where(OutboxEvent.event_type == MISSED_EVENT_TYPE)
        )
    )


async def test_missed_payload_is_silent_alert_that_wakes_ios(monkeypatch):
    from app.services.member import push_send
    from app.services.morning_call.transport import FCMSender

    requests = []

    async def token(creds):
        return "test-access"

    def handle(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, json={"name": "projects/test/messages/3"})

    client_type = httpx.AsyncClient
    monkeypatch.setattr(push_send, "_credentials", lambda: (object(), "test"))
    monkeypatch.setattr(push_send, "_access_token", token)
    monkeypatch.setattr(
        "app.services.morning_call.transport.httpx.AsyncClient",
        lambda **kwargs: client_type(transport=httpx.MockTransport(handle), **kwargs),
    )
    sender = FCMSender(get_settings())
    result = await sender.send_missed(
        token="device-token",
        title="부재중 모닝콜 · 유나",
        body="모닝콜을 놓쳤어요.",
        data={"type": "morning_call_missed", "occurrence_id": "7", "character_id": "3"},
        expires_at=datetime.now(UTC) + timedelta(hours=12),
    )
    await sender.aclose()
    assert result.accepted
    message = requests[0]["message"]
    # Android 는 data message 로 받아 앱이 띄운다.
    assert "notification" not in message
    assert message["data"]["type"] == "morning_call_missed"
    aps = message["apns"]["payload"]["aps"]
    assert "sound" not in aps
    assert aps["content-available"] == 1
    assert aps["alert"]["title"] == "부재중 모닝콜 · 유나"
    headers = message["apns"]["headers"]
    assert headers["apns-push-type"] == "alert"
    # 울리던 회차 알림을 같은 자리에서 바꾼다.
    assert headers["apns-collapse-id"] == "morning-call-7"
