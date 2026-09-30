import pytest
from sqlalchemy import select

from app.models import Member, MemberCharacter
from app.models.morning_call import MorningCallOccurrence
from app.services.auth.jwt_tokens import create_access_token
from tests.services.test_morning_call import due, seed


def headers(member_id):
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


BODY = {"hour": 7, "minute": 30, "timezone": "Asia/Seoul", "weekdays": [0, 1, 2, 3, 4]}


async def test_schedule_crud_is_authenticated_and_idempotent(client, db):
    schedule = await seed(db)
    url = f"/api/v1/characters/{schedule.character_id}/morning-call"
    assert (await client.put(url, json=BODY)).status_code == 401
    first = await client.put(url, json=BODY, headers=headers(schedule.member_id))
    assert first.status_code == 200, first.text
    second = await client.put(url, json=BODY, headers=headers(schedule.member_id))
    assert second.json() == first.json()
    assert first.json()["next_fire_at"].endswith("Z")
    listing = await client.get(
        "/api/v1/me/morning-calls", headers=headers(schedule.member_id)
    )
    assert listing.json()["schedules"] == [first.json()]
    for _ in range(2):
        assert (
            await client.delete(url, headers=headers(schedule.member_id))
        ).status_code == 204
    listing = await client.get(
        "/api/v1/me/morning-calls", headers=headers(schedule.member_id)
    )
    assert listing.json()["schedules"][0]["enabled"] is False


@pytest.mark.parametrize(
    "field,value",
    [
        ("timezone", "not/a-zone"),
        ("timezone", "../UTC"),
        ("hour", 24),
        ("hour", True),
        ("minute", -1),
        ("weekdays", []),
        ("weekdays", [7]),
        ("weekdays", [0, 0]),
        ("weekdays", [True]),
    ],
)
async def test_invalid_schedule_rejected(client, db, field, value):
    db.add(Member(id=1, status="active"))
    await db.commit()
    response = await client.put(
        "/api/v1/characters/1/morning-call",
        json={**BODY, field: value},
        headers=headers(1),
    )
    assert response.status_code == 422


async def test_relationship_and_ownership_are_checked(client, db):
    schedule = await seed(db)
    await due(db)
    occurrence = await db.scalar(select(MorningCallOccurrence))
    db.add(Member(id=999, status="active"))
    await db.commit()
    for path in [
        f"/api/v1/morning-calls/{occurrence.id}/accept",
        f"/api/v1/morning-calls/{occurrence.id}/decline",
    ]:
        assert (await client.post(path, headers=headers(999))).status_code == 404
    assert (
        await client.get(f"/api/v1/morning-calls/{occurrence.id}", headers=headers(999))
    ).status_code == 404
    (await db.scalar(select(MemberCharacter))).cleared_stage_count = 0
    await db.commit()
    response = await client.put(
        f"/api/v1/characters/{schedule.character_id}/morning-call",
        json=BODY,
        headers=headers(schedule.member_id),
    )
    assert response.status_code == 403


async def test_accept_returns_existing_call_contract(client, db):
    schedule = await seed(db)
    await due(db)
    occurrence = await db.scalar(select(MorningCallOccurrence))
    path = f"/api/v1/morning-calls/{occurrence.id}/accept"
    first = await client.post(path, headers=headers(schedule.member_id))
    assert first.status_code == 200, first.text
    second = await client.post(path, headers=headers(schedule.member_id))
    assert second.json()["call_id"] == first.json()["call_id"]
    detail = await client.get(
        f"/api/v1/morning-calls/{occurrence.id}", headers=headers(schedule.member_id)
    )
    assert detail.json()["status"] == "accepted"


async def test_receipt_is_idempotent_and_does_not_reactivate_declined_call(client, db):
    schedule = await seed(db)
    await due(db)
    occurrence = await db.scalar(select(MorningCallOccurrence))
    path = f"/api/v1/morning-calls/{occurrence.id}"
    auth = headers(schedule.member_id)
    assert (await client.post(f"{path}/decline", headers=auth)).status_code == 204
    assert (await client.post(f"{path}/received", headers=auth)).status_code == 204
    first = (await client.get(path, headers=auth)).json()
    assert first["received_at"] is not None
    assert first["status"] == "declined"
    assert (await client.post(f"{path}/received", headers=auth)).status_code == 204
    assert (await client.get(path, headers=auth)).json() == first


async def test_reservation_delivery_receipt_acceptance_flow(client, db, db_session_factory):
    """앱이 사용하는 HTTP 계약과 실제 큐 소비를 한 회차로 이어 검증한다."""
    from datetime import datetime, timedelta, timezone
    from sqlalchemy import func
    from app.config import get_settings
    from app.models import OutboxEvent, VideoChatting
    from app.services.morning_call import delivery
    from tests.services.test_morning_call import Sender

    schedule = await seed(db)
    auth = headers(schedule.member_id)
    url = f"/api/v1/characters/{schedule.character_id}/morning-call"
    saved = await client.put(url, headers=auth, json=BODY)
    assert saved.status_code == 200
    schedule.next_fire_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    await db.commit()
    assert await due(db) == 1
    sender = Sender()
    assert await delivery.deliver_one(db_session_factory, get_settings(), sender)
    assert len(sender.payloads) == 1
    payload = sender.payloads[0]["data"]
    assert str(payload["character_id"]) == str(schedule.character_id)
    path = f'/api/v1/morning-calls/{payload["occurrence_id"]}'
    assert (await client.post(path + "/received", headers=auth)).status_code == 204
    received = (await client.get(path, headers=auth)).json()
    assert received["received_at"] is not None
    assert received["status"] == "pending"
    assert await db.scalar(select(func.count()).select_from(VideoChatting)) == 0
    accepted = await client.post(path + "/accept", headers=auth)
    assert accepted.status_code == 200, accepted.text
    retried = await client.post(path + "/accept", headers=auth)
    assert retried.json()["call_id"] == accepted.json()["call_id"]
    assert await db.scalar(select(func.count()).select_from(VideoChatting)) == 1
    assert not await delivery.deliver_one(db_session_factory, get_settings(), sender)
    assert len(sender.payloads) == 1
    assert await db.scalar(select(OutboxEvent.status)) == "SENT"
