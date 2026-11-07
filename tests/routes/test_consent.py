from datetime import date

from sqlalchemy import func, select

from app.config import get_settings
from app.models.member.member import Member
from app.models.member.action_consent import ActionConsent
from app.models.member.member_consent import MemberConsent, MemberConsentHistory
from app.models.terms.terms_document import TermsDocument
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


async def test_read_version_matches_documents_used_for_localized_acceptance(client, db):
    await _member(db)
    for locale, jurisdiction, version in (("ko-KR", "KR", 6), ("en-US", "GLOBAL", 5)):
        db.add(
            TermsDocument(
                doc_key="terms_of_service",
                version=version,
                consent_version=version,
                locale=locale,
                jurisdiction=jurisdiction,
                title="Terms",
                body="Terms body",
                is_required=True,
                effective_at=date.today(),
            )
        )
    await db.commit()

    english = await client.get(
        "/api/v1/members/me/consent?locale=en-US&jurisdiction=GLOBAL", headers=_auth()
    )
    assert english.status_code == 200
    assert english.json()["current_version"] == 5

    accepted = await client.put(
        "/api/v1/members/me/consent",
        headers=_auth(),
        json={
            "terms_version": english.json()["current_version"],
            "marketing_opt_in": False,
            "source": "ios",
            "locale": "en-US",
            "jurisdiction": "GLOBAL",
        },
    )
    assert accepted.status_code == 200
    assert accepted.json()["consent"]["terms_version"] == 5
    after_acceptance = await client.get(
        "/api/v1/members/me/consent?locale=en-US&jurisdiction=GLOBAL", headers=_auth()
    )
    assert after_acceptance.json()["current_version"] == 5
    assert after_acceptance.json()["consent"]["terms_version"] == 5
    assert (
        await client.get("/api/v1/members/me/consent", headers=_auth())
    ).json()["current_version"] == 6


async def test_apple_signup_can_enter_explore_after_english_consent(client, db, monkeypatch):
    async def apple_claims(_token, _jwks):
        return {"sub": "review-onboarding-user", "email": "review@example.test"}

    monkeypatch.setattr("app.api.routes.auth.verify_apple_id_token", apple_claims)
    for locale, jurisdiction, version in (("ko-KR", "KR", 6), ("en-US", "GLOBAL", 5)):
        for key in ("terms_of_service", "privacy_consent"):
            db.add(
                TermsDocument(
                    doc_key=key,
                    version=version,
                    consent_version=version,
                    locale=locale,
                    jurisdiction=jurisdiction,
                    title=key,
                    body="Terms body",
                    is_required=True,
                    effective_at=date.today(),
                )
            )
    await db.commit()

    login = await client.post("/api/v1/auth/apple", json={"id_token": "review-id-token"})
    assert login.status_code == 200
    assert login.json()["is_new_user"] is True
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}

    preference = await client.patch(
        "/api/v1/members/me/preferences", headers=headers, json={"preferred_locale": "en-US"}
    )
    assert preference.status_code == 200
    profile = await client.patch(
        "/api/v1/members/me",
        headers=headers,
        json={"nickname": "Reviewer", "birth_date": "2000-01-01", "gender": "none"},
    )
    assert profile.status_code == 200

    terms = await client.get("/api/v1/terms?locale=en-US&jurisdiction=GLOBAL")
    assert terms.status_code == 200
    assert terms.json()["consent_version"] == 5
    consent = await client.get(
        "/api/v1/members/me/consent?locale=en-US&jurisdiction=GLOBAL", headers=headers
    )
    assert consent.status_code == 200
    assert consent.json()["current_version"] == terms.json()["consent_version"]
    assert consent.json()["consent"] is None

    accepted = await client.put(
        "/api/v1/members/me/consent",
        headers=headers,
        json={
            "terms_version": terms.json()["consent_version"],
            "marketing_opt_in": False,
            "source": "ios",
            "locale": "en-US",
            "jurisdiction": "GLOBAL",
        },
    )
    assert accepted.status_code == 200
    assert accepted.json()["consent"]["required_terms_agreed_at"] is not None
    assert (await client.get("/api/v1/explore", headers=headers)).status_code == 200
    after_relaunch = await client.get(
        "/api/v1/members/me/consent?locale=en-US&jurisdiction=GLOBAL", headers=headers
    )
    assert after_relaunch.status_code == 200
    assert after_relaunch.json()["consent"]["terms_version"] == after_relaunch.json()["current_version"]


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
    assert body["consent"]["terms_locale"] == "ko-KR"
    assert body["consent"]["terms_jurisdiction"] == "KR"
    assert body["consent"]["required_terms_agreed_at"] is not None
    assert body["consent"]["marketing_opt_in"] is True
    assert body["consent"]["marketing_updated_at"] is not None

    state = await db.scalar(select(MemberConsent).where(MemberConsent.member_id == 1))
    assert state is not None
    assert (state.terms_locale, state.terms_jurisdiction) == ("ko-KR", "KR")
    history = (await db.scalars(select(MemberConsentHistory))).all()
    assert [(item.event_type, item.marketing_opt_in, item.source) for item in history] == [
        ("terms_accepted", True, "ios")
    ]
    assert (history[0].terms_locale, history[0].terms_jurisdiction) == ("ko-KR", "KR")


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


async def test_accept_rejects_known_minor(client, db):
    await _member(db)
    member = await db.get(Member, 1)
    member.birth_date = date.today().replace(year=date.today().year - 16) + timedelta(days=1)
    await db.flush()

    response = await client.put(
        "/api/v1/members/me/consent",
        headers=_auth(),
        json={"terms_version": 1, "marketing_opt_in": False, "source": "web"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "만 16세 이상만 서비스를 이용할 수 있습니다."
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


async def test_action_consent_records_current_document_versions_and_is_idempotent(client, db):
    await _member(db)
    for key, version in (
        ("payment_terms", 2),
        ("payment_privacy_consent", 3),
        ("payment_third_party", 4),
    ):
        db.add(
            TermsDocument(
                doc_key=key,
                version=version,
                consent_version=1,
                title=key,
                body="body",
                is_required=False,
                effective_at=date.today(),
            )
        )
    await db.commit()

    payload = {"action": "payment", "request_id": "payment-request-1", "source": "web"}
    response = await client.post(
        "/api/v1/members/me/consent/actions", headers=_auth(), json=payload
    )
    assert response.status_code == 200
    assert response.json()["document_versions"] == {
        "payment_terms": 2,
        "payment_privacy_consent": 3,
        "payment_third_party": 4,
    }
    assert response.json()["locale"] == "ko-KR"
    assert response.json()["jurisdiction"] == "KR"

    again = await client.post(
        "/api/v1/members/me/consent/actions", headers=_auth(), json=payload
    )
    assert again.status_code == 200
    assert again.json()["occurred_at"] == response.json()["occurred_at"]
    assert await db.scalar(select(func.count(ActionConsent.id))) == 1


async def test_action_consent_records_the_localized_documents_shown(client, db):
    await _member(db)
    for key in ("payment_terms", "payment_privacy_consent", "payment_third_party"):
        db.add(
            TermsDocument(
                doc_key=key,
                version=7,
                consent_version=2,
                locale="en-US",
                jurisdiction="GLOBAL",
                title=key,
                body="English body",
                is_required=False,
                effective_at=date.today(),
            )
        )
    await db.commit()

    response = await client.post(
        "/api/v1/members/me/consent/actions",
        headers=_auth(),
        json={
            "action": "payment",
            "request_id": "english-payment",
            "source": "web",
            "locale": "en-US",
            "jurisdiction": "US",
        },
    )

    assert response.status_code == 200
    assert response.json()["locale"] == "en-US"
    assert response.json()["jurisdiction"] == "GLOBAL"
    assert set(response.json()["document_versions"].values()) == {7}


async def test_action_consent_fails_closed_when_document_is_not_published(client, db):
    await _member(db)
    response = await client.post(
        "/api/v1/members/me/consent/actions",
        headers=_auth(),
        json={
            "action": "identity_verification",
            "request_id": "identity-1",
            "source": "web",
        },
    )
    assert response.status_code == 503
    assert await db.scalar(select(func.count(ActionConsent.id))) == 0
from datetime import date, timedelta
