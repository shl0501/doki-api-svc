import pytest

from app.models.member.content_locale import DEFAULT_CONTENT_LOCALE
from app.services.auth import create_access_token


def _auth(member_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _make_member(db, member_id: int, **kw):
    from app.models.member.member import Member

    member = Member(id=member_id, status="active", **kw)
    db.add(member)
    await db.flush()
    return member


async def test_me_exposes_default_content_locale(client, db):
    await _make_member(db, 1, nickname="유저")

    r = await client.get("/api/v1/members/me", headers=_auth(1))

    assert r.status_code == 200
    assert r.json()["content_locale"] == DEFAULT_CONTENT_LOCALE == "ko"


async def test_preferences_patch_updates_locale_and_get_returns_it(client, db):
    await _make_member(db, 1, nickname="유저")

    r = await client.patch(
        "/api/v1/members/me/preferences",
        headers=_auth(1),
        json={"content_locale": "en"},
    )
    assert r.status_code == 200
    assert r.json() == {"content_locale": "en"}

    separate = await client.get("/api/v1/members/me", headers=_auth(1))
    assert separate.status_code == 200
    assert separate.json()["content_locale"] == "en"

    ja = await client.patch(
        "/api/v1/members/me/preferences",
        headers=_auth(1),
        json={"content_locale": "ja"},
    )
    assert ja.status_code == 200
    assert ja.json()["content_locale"] == "ja"


@pytest.mark.parametrize("locale", ["ko", "en", "ja", "hi"])
async def test_preferences_persist_across_db_sessions(request_scoped_client, db, locale):
    await _make_member(db, 1, nickname="유저")
    await db.commit()

    r = await request_scoped_client.patch(
        "/api/v1/members/me/preferences",
        headers=_auth(1),
        json={"content_locale": locale},
    )
    assert r.status_code == 200

    separate = await request_scoped_client.get(
        "/api/v1/members/me", headers=_auth(1)
    )
    assert separate.status_code == 200
    assert separate.json()["content_locale"] == locale


async def test_hindi_ui_preference_persists_independently_of_content_language(
    request_scoped_client, db, db_session_factory,
):
    from app.models.member.member import Member

    await _make_member(db, 1, nickname="유저")
    await db.commit()
    for payload in ({"preferred_locale": "hi-IN"}, {"content_locale": "hi"}):
        response = await request_scoped_client.patch(
            "/api/v1/members/me/preferences", headers=_auth(1), json=payload,
        )
        assert response.status_code == 200
        assert response.json() == payload
    async with db_session_factory() as separate:
        member = await separate.get(Member, 1)
        assert (member.content_locale, member.preferred_locale) == ("hi", "hi-IN")
    response = await request_scoped_client.patch(
        "/api/v1/members/me/preferences", headers=_auth(1), json={"content_locale": "en"},
    )
    assert response.status_code == 200
    me = (await request_scoped_client.get("/api/v1/members/me", headers=_auth(1))).json()
    assert (me["content_locale"], me["preferred_locale"]) == ("en", "hi-IN")


async def test_preferences_are_isolated_between_accounts(client, db):
    await _make_member(db, 1, nickname="유저1")
    await _make_member(db, 2, nickname="유저2")

    r = await client.patch(
        "/api/v1/members/me/preferences",
        headers=_auth(1),
        json={"content_locale": "en"},
    )
    assert r.status_code == 200

    other = await client.get("/api/v1/members/me", headers=_auth(2))
    assert other.status_code == 200
    assert other.json()["content_locale"] == "ko"


async def test_preferences_require_authentication(client, db):
    await _make_member(db, 1, nickname="유저")

    r = await client.patch(
        "/api/v1/members/me/preferences", json={"content_locale": "en"}
    )

    assert r.status_code == 401


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"content_locale": None},
        {"content_locale": "fr"},
        {"content_locale": "hi-IN"},
        {"preferred_locale": "hi"},
        {"preferred_locale": "HI-IN"},
        {"preferred_locale": None},
        {"content_locale": "hi", "preferred_locale": "hi-IN"},
        {"content_locale": "en", "nickname": "바보"},
    ],
)
async def test_preferences_reject_bad_payloads(client, db, payload):
    await _make_member(db, 1, nickname="유저")

    r = await client.patch(
        "/api/v1/members/me/preferences", headers=_auth(1), json=payload
    )

    assert r.status_code == 422


@pytest.mark.parametrize("locale", ["en", "hi"])
async def test_profile_patch_preserves_content_locale(client, db, locale):
    await _make_member(db, 1, nickname="유저")
    await client.patch(
        "/api/v1/members/me/preferences",
        headers=_auth(1),
        json={"content_locale": locale},
    )

    r = await client.patch(
        "/api/v1/members/me",
        headers=_auth(1),
        json={"nickname": "새닉네임", "birth_date": "2000-01-01", "gender": "none"},
    )

    assert r.status_code == 200
    assert r.json()["content_locale"] == locale
    assert r.json()["nickname"] == "새닉네임"


async def test_profile_patch_still_requires_profile_fields(client, db):
    await _make_member(db, 1, nickname="유저")

    r = await client.patch(
        "/api/v1/members/me",
        headers=_auth(1),
        json={"nickname": "언어만바꾸고싶다"},
    )

    assert r.status_code == 422


@pytest.mark.parametrize("locale", ["en", "hi"])
async def test_social_login_upsert_preserves_stored_content_locale(db, locale):
    from app.models.member.member_social_auth import MemberSocialAuth
    from app.services.member.upsert import get_or_create_social_member

    member = await _make_member(db, 1, nickname="유저", content_locale=locale)
    db.add(
        MemberSocialAuth(
            member_id=member.id, social_type="apple", social_account="sub-1"
        )
    )
    await db.flush()

    found, is_new = await get_or_create_social_member(
        db,
        social_type="apple",
        social_id="sub-1",
        email="new@example.com",
        nickname="갱신닉네임",
    )

    assert found.id == member.id
    assert is_new is False
    assert found.content_locale == locale


async def test_ui_and_content_preferences_are_independent(client, db):
    await _make_member(db, 1, nickname="유저")
    for payload in ({"preferred_locale": "en-US"}, {"content_locale": "ja"}):
        response = await client.patch("/api/v1/members/me/preferences", headers=_auth(1), json=payload)
        assert response.status_code == 200
        assert response.json() == payload
    me = (await client.get("/api/v1/members/me", headers=_auth(1))).json()
    assert me["preferred_locale"] == "en-US"
    assert me["content_locale"] == "ja"


def test_member_metadata_keeps_both_locale_constraints():
    from app.models.member.member import Member
    names = {constraint.name for constraint in Member.__table__.constraints}
    assert {"ck_member_preferred_locale", "ck_member_content_locale"} <= names
