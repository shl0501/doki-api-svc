from sqlalchemy import func, select

from app.config import get_settings
from app.models.member.member import Member
from app.models.member.member_consent import MemberConsent, MemberConsentHistory
from app.services.auth import create_access_token


def _auth(member_id: int = 1) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _member(db) -> None:
    db.add(Member(id=1, status="active", email="consent@test.local"))
    await db.flush()


async def test_consent_endpoints_require_auth(client):
    assert (await client.get("/api/v1/members/me/consent")).status_code == 401
    assert (
        await client.put(
            "/api/v1/members/me/consent",
            json={"terms_version": 1, "marketing_opt_in": True, "source": "ios"},
        )
    ).status_code == 401
    assert (
        await client.patch(
            "/api/v1/members/me/consent/marketing",
            json={"marketing_opt_in": False, "source": "web"},
        )
    ).status_code == 401


async def test_read_without_record_returns_server_version(client, db):
    await _member(db)
    response = await client.get("/api/v1/members/me/consent", headers=_auth())
    assert response.status_code == 200
    assert response.json() == {
        "current_version": get_settings().terms_consent_version,
        "consent": None,
    }


async def test_accept_persists_current_state_and_audit_history(client, db):
    await _member(db)
    response = await client.put(
        "/api/v1/members/me/consent",
        headers=_auth(),
        json={"terms_version": 1, "marketing_opt_in": True, "source": "ios"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["current_version"] == 1
    assert body["consent"]["terms_version"] == 1
    assert body["consent"]["required_terms_agreed_at"] is not None
    assert body["consent"]["marketing_opt_in"] is True
    assert body["consent"]["marketing_updated_at"] is not None

    state = await db.scalar(select(MemberConsent).where(MemberConsent.member_id == 1))
    assert state is not None
    history = (await db.scalars(select(MemberConsentHistory))).all()
    assert [(item.event_type, item.marketing_opt_in, item.source) for item in history] == [
        ("terms_accepted", True, "ios")
    ]


async def test_accept_rejects_stale_terms_version(client, db, monkeypatch):
    await _member(db)
    monkeypatch.setattr(get_settings(), "terms_consent_version", 2)
    response = await client.put(
        "/api/v1/members/me/consent",
        headers=_auth(),
        json={"terms_version": 1, "marketing_opt_in": False, "source": "web"},
    )
    assert response.status_code == 409
    assert await db.scalar(select(func.count(MemberConsent.id))) == 0


async def test_marketing_withdrawal_updates_state_and_appends_history(client, db):
    await _member(db)
    await client.put(
        "/api/v1/members/me/consent",
        headers=_auth(),
        json={"terms_version": 1, "marketing_opt_in": True, "source": "ios"},
    )
    response = await client.patch(
        "/api/v1/members/me/consent/marketing",
        headers=_auth(),
        json={"marketing_opt_in": False, "source": "web"},
    )
    assert response.status_code == 200
    assert response.json()["consent"]["marketing_opt_in"] is False

    history = (await db.scalars(select(MemberConsentHistory).order_by(MemberConsentHistory.id))).all()
    assert [item.event_type for item in history] == ["terms_accepted", "marketing_opted_out"]
    assert history[-1].source == "web"

    # 같은 상태 재요청은 멱등이며 감사 이력을 불필요하게 늘리지 않는다.
    again = await client.patch(
        "/api/v1/members/me/consent/marketing",
        headers=_auth(),
        json={"marketing_opt_in": False, "source": "web"},
    )
    assert again.status_code == 200
    assert await db.scalar(select(func.count(MemberConsentHistory.id))) == 2


async def test_legacy_member_can_set_marketing_without_faking_terms_acceptance(client, db):
    await _member(db)
    response = await client.patch(
        "/api/v1/members/me/consent/marketing",
        headers=_auth(),
        json={"marketing_opt_in": True, "source": "ios"},
    )
    assert response.status_code == 200
    consent = response.json()["consent"]
    assert consent["terms_version"] is None
    assert consent["required_terms_agreed_at"] is None
    assert consent["marketing_opt_in"] is True
