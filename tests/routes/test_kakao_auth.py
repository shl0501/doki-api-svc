import pytest

from app.models.member.member import Member


@pytest.fixture
def fake_kakao(monkeypatch):
    async def _verify(_token, _client):
        return {"sub": "kakao-1", "email": "k@ex.com", "name": "카카오유저"}
    monkeypatch.setattr("app.api.routes.auth.verify_kakao_access_token", _verify)


async def test_kakao_login_persists_member(client, db, fake_kakao):
    r = await client.post("/api/v1/auth/kakao", json={"access_token": "x" * 20})
    assert r.status_code == 200
    body = r.json()
    assert body["is_new_user"] is True
    assert body["access_token"] and body["refresh_token"]
    assert body["member"]["email"] == "k@ex.com"

    mid = body["member"]["id"]
    member = await db.get(Member, mid)
    assert member is not None and member.status == "active"


async def test_second_kakao_login_same_sub_not_new(client, db, fake_kakao):
    r1 = await client.post("/api/v1/auth/kakao", json={"access_token": "x" * 20})
    r2 = await client.post("/api/v1/auth/kakao", json={"access_token": "x" * 20})
    assert r2.json()["is_new_user"] is False
    assert r2.json()["member"]["id"] == r1.json()["member"]["id"]


async def test_kakao_rejects_empty_access_token(client, db):
    r = await client.post("/api/v1/auth/kakao", json={"access_token": ""})
    assert r.status_code == 422
    assert r.json() == {
        "detail": [
            {
                "type": "string_too_short",
                "loc": ["body", "access_token"],
                "msg": "String should have at least 1 character",
                "input": "",
                "ctx": {"min_length": 1},
            }
        ]
    }


async def test_kakao_web_code_is_exchanged_server_side(client, db, monkeypatch):
    seen = {}

    async def _exchange(code, redirect_uri, _client):
        seen.update(code=code, redirect_uri=redirect_uri)
        return "server-issued-access-token"

    async def _verify(token, _client):
        seen["token"] = token
        return {"sub": "kakao-web-1", "email": "web@ex.com", "name": "웹유저"}

    monkeypatch.setattr("app.api.routes.auth.exchange_kakao_authorization_code", _exchange)
    monkeypatch.setattr("app.api.routes.auth.verify_kakao_access_token", _verify)

    response = await client.post(
        "/api/v1/auth/kakao/code",
        json={"code": "authorization-code", "redirect_uri": "https://dev.dokilabs.com/login"},
    )

    assert response.status_code == 200
    assert response.json()["member"]["email"] == "web@ex.com"
    assert seen == {
        "code": "authorization-code",
        "redirect_uri": "https://dev.dokilabs.com/login",
        "token": "server-issued-access-token",
    }


async def test_kakao_web_code_rejects_non_http_redirect(client):
    response = await client.post(
        "/api/v1/auth/kakao/code",
        json={"code": "authorization-code", "redirect_uri": "javascript:alert(1)"},
    )

    assert response.status_code == 422
