"""앱 출시 알림 사전신청."""

import pytest
from sqlalchemy import func, select

from app.api.routes import preregistrations
from app.config import get_settings
from app.models.member.member import Member
from app.models.system.preregistration import Preregistration
from app.services.auth import create_access_token
from app.services.credit import get_balance
from tests.app_settings_seed import set_app_setting


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _count(db) -> int:
    return await db.scalar(select(func.count()).select_from(Preregistration))


async def test_anyone_can_preregister_without_an_account(client, db):
    r = await client.post(
        "/api/v1/preregistrations",
        json={"contact": "  someone@example.com ", "privacy_agreed": True},
    )

    assert r.status_code == 201, r.text
    assert r.json()["already_registered"] is False
    row = await db.scalar(select(Preregistration))
    assert row.contact == "someone@example.com"
    assert row.member_id is None
    assert row.source == "web_banner"
    assert row.privacy_agreed is True
    assert row.marketing_agreed is False


async def test_contact_is_kept_as_written_whatever_it_is(client, db):
    r = await client.post(
        "/api/v1/preregistrations",
        json={
            "contact": "010-1234-5678",
            "privacy_agreed": True,
            "marketing_agreed": True,
            "locale": "ko-KR",
        },
    )

    assert r.status_code == 201
    row = await db.scalar(select(Preregistration))
    assert row.contact == "010-1234-5678"
    assert row.marketing_agreed is True
    assert row.locale == "ko-KR"


async def test_member_is_recorded_when_signed_in(client, db):
    db.add(Member(id=7, status="active"))
    await db.flush()

    r = await client.post(
        "/api/v1/preregistrations",
        json={"contact": "me@example.com", "privacy_agreed": True},
        headers=_auth(7),
    )

    assert r.status_code == 201
    assert (await db.scalar(select(Preregistration))).member_id == 7


async def test_same_contact_twice_keeps_one_row(client, db):
    body = {"contact": "twice@example.com", "privacy_agreed": True}
    first = await client.post("/api/v1/preregistrations", json=body)
    second = await client.post(
        "/api/v1/preregistrations", json={**body, "marketing_agreed": True}
    )

    assert second.status_code == 201
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["already_registered"] is True
    assert await _count(db) == 1
    # 나중에 한 동의는 받아 적는다. 동의를 거둔 것으로 덮어쓰지는 않는다.
    assert (await db.scalar(select(Preregistration))).marketing_agreed is True


async def test_privacy_consent_is_required(client, db):
    r = await client.post(
        "/api/v1/preregistrations",
        json={"contact": "no-consent@example.com", "privacy_agreed": False},
    )

    assert r.status_code == 400
    assert await _count(db) == 0


async def test_too_short_or_too_long_contact_is_rejected(client, db):
    short = await client.post(
        "/api/v1/preregistrations", json={"contact": " a ", "privacy_agreed": True}
    )
    long = await client.post(
        "/api/v1/preregistrations", json={"contact": "a" * 201, "privacy_agreed": True}
    )

    assert short.status_code == 422
    assert long.status_code == 422
    assert await _count(db) == 0


async def test_preregistration_is_closed_with_the_offer_switch(client, db):
    await set_app_setting(db, "promo.preregister.enabled", "false")

    r = await client.post(
        "/api/v1/preregistrations",
        json={"contact": "late@example.com", "privacy_agreed": True},
    )

    assert r.status_code == 409
    assert await _count(db) == 0


@pytest.fixture
def notified(monkeypatch):
    calls: list[dict] = []

    async def fake(url, **kwargs):
        calls.append({"url": url, **kwargs})
        return True

    monkeypatch.setattr(preregistrations, "notify_preregistration", fake)
    monkeypatch.setattr(
        get_settings(), "preregister_notify_webhook_url", "https://discord.com/api/webhooks/1/abc"
    )
    return calls


async def test_operator_is_told_about_a_new_preregistration(client, db, notified):
    await client.post(
        "/api/v1/preregistrations",
        json={"contact": "first@example.com", "privacy_agreed": True},
    )
    r = await client.post(
        "/api/v1/preregistrations",
        json={"contact": "second@example.com", "privacy_agreed": True, "marketing_agreed": True},
    )

    assert r.status_code == 201
    assert [(c["contact"], c["total"], c["marketing_agreed"]) for c in notified] == [
        ("first@example.com", 1, False),
        ("second@example.com", 2, True),
    ]


async def test_operator_is_not_told_twice_about_the_same_contact(client, db, notified):
    body = {"contact": "again@example.com", "privacy_agreed": True}
    await client.post("/api/v1/preregistrations", json=body)
    await client.post("/api/v1/preregistrations", json=body)

    assert len(notified) == 1


async def test_nothing_is_sent_when_no_channel_is_configured(client, db, monkeypatch):
    calls: list = []

    async def fake(url, **kwargs):
        calls.append(url)
        return True

    monkeypatch.setattr(preregistrations, "notify_preregistration", fake)
    monkeypatch.setattr(get_settings(), "preregister_notify_webhook_url", "")

    r = await client.post(
        "/api/v1/preregistrations",
        json={"contact": "quiet@example.com", "privacy_agreed": True},
    )

    assert r.status_code == 201
    assert calls == []


# ── 보너스 ────────────────────────────────────────────────────────
# 보너스는 신청할 때 주지 않는다. 신청한 휴대폰 번호로 본인인증을 마쳤을 때 준다
# (tests/routes/test_identity_api.py). 여기서는 신청 응답이 약속을 제대로 알리는지 본다.


async def test_phone_registration_is_promised_the_bonus(client, db):
    r = await client.post(
        "/api/v1/preregistrations",
        json={"contact": "010-1234-5678", "privacy_agreed": True},
    )

    assert r.json()["bonus_credits"] == 30
    assert r.json()["bonus_eligible"] is True
    assert (await db.scalar(select(Preregistration))).contact_phone == "01012345678"


async def test_email_registration_is_not_eligible(client, db):
    r = await client.post(
        "/api/v1/preregistrations",
        json={"contact": "mail@example.com", "privacy_agreed": True},
    )

    assert r.json()["bonus_eligible"] is False
    assert (await db.scalar(select(Preregistration))).contact_phone is None


async def test_signing_up_alone_pays_nothing(client, db):
    db.add(Member(id=7, status="active"))
    await db.flush()

    await client.post(
        "/api/v1/preregistrations",
        json={"contact": "010-1234-5678", "privacy_agreed": True},
        headers=_auth(7),
    )

    assert await get_balance(db, 7) == (0, 0, 0)


async def test_no_bonus_promise_when_the_operator_sets_it_to_zero(client, db):
    await set_app_setting(db, "promo.preregister.bonus_credits", "0")

    r = await client.post(
        "/api/v1/preregistrations",
        json={"contact": "010-1234-5678", "privacy_agreed": True},
    )

    assert r.json()["bonus_credits"] == 0
    assert r.json()["bonus_eligible"] is False
