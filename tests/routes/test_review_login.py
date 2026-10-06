"""심사용 로그인 — 설정이 없으면 닫히고, 들어온 계정은 본인인증을 마친 성인이다."""

import hashlib

import pytest

from app.config import get_settings

PASSWORD = "review-pass-for-tests"


@pytest.fixture
def review_account(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "review_login_id", "kg-review", raising=False)
    monkeypatch.setattr(
        settings, "review_login_password_sha256", hashlib.sha256(PASSWORD.encode()).hexdigest(), raising=False
    )


async def test_closed_when_not_configured(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "review_login_id", "", raising=False)
    monkeypatch.setattr(settings, "review_login_password_sha256", "", raising=False)
    r = await client.post("/api/v1/auth/review", json={"login_id": "", "password": "x"})
    assert r.status_code in (404, 422)
    r = await client.post("/api/v1/auth/review", json={"login_id": "kg-review", "password": PASSWORD})
    assert r.status_code == 404


async def test_wrong_password_is_rejected(client, review_account):
    r = await client.post("/api/v1/auth/review", json={"login_id": "kg-review", "password": "nope"})
    assert r.status_code == 401
    r = await client.post("/api/v1/auth/review", json={"login_id": "other", "password": PASSWORD})
    assert r.status_code == 401


async def test_review_member_is_a_verified_adult_and_reuses_one_account(client, db, review_account):
    from app.services.content_access import viewer_is_adult

    first = await client.post("/api/v1/auth/review", json={"login_id": "kg-review", "password": PASSWORD})
    assert first.status_code == 200, first.text
    member_id = first.json()["member"]["id"]
    assert await viewer_is_adult(db, member_id), "심사 계정이 결제 전 본인인증에 막힌다"

    again = await client.post("/api/v1/auth/review", json={"login_id": "kg-review", "password": PASSWORD})
    assert again.json()["member"]["id"] == member_id
    assert again.json()["is_new_user"] is False
