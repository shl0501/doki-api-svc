import pytest

from app.services import auth as auth_service


@pytest.fixture
def fake_google(monkeypatch):
    async def _verify(_token, _client):
        return {"sub": "g-1", "email": "u@ex.com", "name": "U"}
    monkeypatch.setattr("app.api.routes.auth.verify_google_id_token", _verify)


async def test_refresh_rotates_token(client, db, fake_google):
    login = (await client.post("/api/v1/auth/google", json={"id_token": "x" * 20})).json()
    r = await client.post("/api/v1/auth/refresh", json={"refresh_token": login["refresh_token"]})
    assert r.status_code == 200
    body = r.json()
    assert body["access_token"] and body["refresh_token"]
    assert body["refresh_token"] != login["refresh_token"]


async def test_refresh_rejects_bad_token(client, db):
    r = await client.post("/api/v1/auth/refresh", json={"refresh_token": "nope"})
    assert r.status_code == 401


async def test_guest_creates_member(client, db):
    r = await client.post("/api/v1/auth/guest", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["access_token"] and body["refresh_token"]
    assert body["member"]["nickname"] is None
    assert body["is_new_user"] is True
