"""Permission reports are device state, not FCM token registrations."""

from uuid import uuid4

from sqlalchemy import func, select

from app.models.member.member import Member
from app.models.member.member_notification_permission import MemberNotificationPermission
from app.services.auth import create_access_token


async def _member(db, status="active"):
    row = Member(status=status)
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


def _auth(member_id):
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def test_report_updates_same_installation_without_fcm_token(client, db):
    member = await _member(db)
    installation_id = str(uuid4())
    body = {"installation_id": installation_id, "platform": "android", "permission_status": "denied"}
    assert (await client.post("/api/v1/me/notification-permission", json=body, headers=_auth(member.id))).status_code == 200
    body["permission_status"] = "authorized"
    assert (await client.post("/api/v1/me/notification-permission", json=body, headers=_auth(member.id))).json() == {"recorded": True}
    rows = (await db.scalars(select(MemberNotificationPermission))).all()
    assert len(rows) == 1
    assert rows[0].permission_status == "authorized"
    assert rows[0].member_id == member.id


async def test_guest_can_report_and_same_installation_changes_owner(client, db):
    guest = await _member(db, "guest")
    member = await _member(db)
    installation_id = str(uuid4())
    body = {"installation_id": installation_id, "platform": "ios", "permission_status": "provisional"}
    await client.post("/api/v1/me/notification-permission", json=body, headers=_auth(guest.id))
    await client.post("/api/v1/me/notification-permission", json=body, headers=_auth(member.id))
    row = await db.get(MemberNotificationPermission, installation_id)
    assert row.member_id == member.id
    assert await db.scalar(select(func.count()).select_from(MemberNotificationPermission)) == 1


async def test_signout_only_removes_current_owner_and_requires_auth(client, db):
    owner = await _member(db)
    stranger = await _member(db)
    installation_id = str(uuid4())
    body = {"installation_id": installation_id, "platform": "ios", "permission_status": "authorized"}
    assert (await client.post("/api/v1/me/notification-permission", json=body)).status_code == 401
    await client.post("/api/v1/me/notification-permission", json=body, headers=_auth(owner.id))
    result = await client.request("DELETE", "/api/v1/me/notification-permission", json={"installation_id": installation_id}, headers=_auth(stranger.id))
    assert result.status_code == 200
    assert await db.get(MemberNotificationPermission, installation_id) is not None
    await client.request("DELETE", "/api/v1/me/notification-permission", json={"installation_id": installation_id}, headers=_auth(owner.id))
    assert await db.get(MemberNotificationPermission, installation_id) is None
