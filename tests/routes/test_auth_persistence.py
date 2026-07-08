import pytest

from app.models.member.member import Member
from app.services import auth as auth_service


@pytest.fixture
def fake_google(monkeypatch):
    async def _verify(_token):
        return {"sub": "google-sub-1", "email": "u@ex.com", "name": "유저"}
    monkeypatch.setattr("app.api.routes.auth.verify_google_id_token", _verify)


async def test_google_login_persists_member(client, db, fake_google):
    r = await client.post("/api/v1/auth/google", json={"id_token": "x" * 20})
    assert r.status_code == 200
    body = r.json()
    assert body["is_new_user"] is True
    assert body["access_token"] and body["refresh_token"]
    assert body["member"]["email"] == "u@ex.com"

    mid = body["member"]["id"]
    member = await db.get(Member, mid)
    assert member is not None and member.status == "active"


async def test_second_login_same_sub_not_new(client, db, fake_google):
    r1 = await client.post("/api/v1/auth/google", json={"id_token": "x" * 20})
    r2 = await client.post("/api/v1/auth/google", json={"id_token": "x" * 20})
    assert r2.json()["is_new_user"] is False
    assert r2.json()["member"]["id"] == r1.json()["member"]["id"]
