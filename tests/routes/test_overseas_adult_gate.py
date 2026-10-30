"""해외 접속자의 성인 콘텐츠 자기 신고 게이트(2026-10-07).

국내(KR·헤더 없음)는 본인인증 성인만 성인 콘텐츠를 본다 — 바뀌지 않는다.
해외는 "18세 이상" 자기 신고로 열리고, 원격 설정의 차단 나라·미국 주는 누구도 못 본다.
"""

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app.models.character.character import Character
from app.models.member.member import Member
from app.models.member.member_identity import MemberIdentity
from app.services.auth import create_access_token
from app.services.viewer_region import parse_viewer_region
from tests.app_settings_seed import delete_app_setting, set_app_setting

WEB = {"X-Client-Platform": "web"}
SELF_DECLARE = "/api/v1/members/me/adult-self-declaration"


def _auth(member_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


def _from(country: str | None, region: str | None = None) -> dict[str, str]:
    # 국가 헤더는 CloudFront 가 붙인 것으로 믿는다 — 위조 차단은 ALB 규칙(infra) 몫이라 여기서 보지 않는다.
    headers = dict(WEB)
    if country is not None:
        headers["CloudFront-Viewer-Country"] = country
    if region is not None:
        headers["CloudFront-Viewer-Country-Region"] = region
    return headers


async def _seed(db) -> None:
    """1: 생년월일 등록 성인, 2: 인증 미성년, 3: 인증 성인, 4: 게스트. 캐릭터 2 가 성인용."""
    db.add_all(
        [
            Member(id=1, status="active", birth_date=date(1995, 1, 1)),
            Member(id=2, status="active"),
            Member(id=3, status="active"),
            Member(id=4, status="guest"),
        ]
    )
    await db.flush()
    verified_at = datetime.now(timezone.utc)
    db.add_all(
        [
            MemberIdentity(
                member_id=2,
                identity_verification_id="iv-minor",
                birth_date=date(2012, 1, 1),
                verified_at=verified_at,
            ),
            MemberIdentity(
                member_id=3,
                identity_verification_id="iv-adult",
                birth_date=date(1995, 1, 1),
                verified_at=verified_at,
            ),
            Character(id=1, name="전체", handle="all", is_active=True, audience_rating="ALL"),
            Character(id=2, name="성인", handle="adult", is_active=True, audience_rating="ADULT"),
        ]
    )
    await db.flush()


async def _gate(client, member_id: int, headers: dict[str, str]):
    response = await client.get("/api/v1/identity/me", headers=_auth(member_id) | headers)
    assert response.status_code == 200
    return response.json()["adult_gate"]


async def _profile(client, member_id: int, headers: dict[str, str]):
    return await client.get("/api/v1/characters/2", headers=_auth(member_id) | headers)


def test_region_parsing_defaults_to_korea_and_strips_country_prefix():
    assert parse_viewer_region(None, None).country == "KR"
    assert parse_viewer_region("", "TX").is_domestic
    assert parse_viewer_region("XX", None).country == "KR"
    assert parse_viewer_region("us", "US-TX").subdivision == "TX"
    assert parse_viewer_region("JP", "13").subdivision == "13"


async def test_domestic_unverified_stays_locked_and_cannot_self_declare(client, db):
    await _seed(db)
    for headers in (_from(None), _from("KR", "11")):
        assert await _gate(client, 1, headers) == "identity"
        denied = await _profile(client, 1, headers)
        assert denied.status_code == 403
        assert denied.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"

        refused = await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(1) | headers)
        assert refused.status_code == 409
        assert refused.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"

    assert (await db.scalar(select(Member.adult_self_declared_at).where(Member.id == 1))) is None
    # 국내 인증 성인은 그대로 열린다.
    assert await _gate(client, 3, _from(None)) is None
    assert (await _profile(client, 3, _from(None))).status_code == 200


@pytest.mark.parametrize(("country", "region"), [("JP", "13"), ("IN", "MH"), ("US", "CA")])
async def test_overseas_self_declaration_opens_adult_content(client, db, country, region):
    await _seed(db)
    headers = _from(country, region)

    assert await _gate(client, 1, headers) == "self_declare"
    denied = await _profile(client, 1, headers)
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "ADULT_SELF_DECLARATION_REQUIRED"

    # "아니오"는 아무것도 기록하지 않는다.
    declined = await client.post(SELF_DECLARE, json={"is_adult": False}, headers=_auth(1) | headers)
    assert declined.status_code == 200
    assert declined.json()["adult_gate"] == "self_declare"

    declared = await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(1) | headers)
    assert declared.status_code == 200
    assert declared.json()["adult_gate"] is None
    assert declared.json()["country"] == country

    assert await _gate(client, 1, headers) is None
    assert (await _profile(client, 1, headers)).status_code == 200

    member = await db.get(Member, 1)
    await db.refresh(member)
    assert member.adult_self_declared_at is not None
    assert member.adult_self_declared_country == country
    assert member.adult_self_declared_region == region

    # 같은 회원이 한국에서 접속하면 다시 본인인증이 필요하다.
    assert await _gate(client, 1, _from("KR")) == "identity"
    assert (await _profile(client, 1, _from("KR"))).status_code == 403


async def test_guest_without_birth_date_cannot_self_declare_overseas(client, db):
    await _seed(db)
    headers = _from("JP")
    assert await _gate(client, 4, headers) == "underage"
    declared = await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(4) | headers)
    assert declared.status_code == 403
    assert declared.json()["detail"]["code"] == "ADULT_REQUIRED"
    assert (await _profile(client, 4, headers)).status_code == 403


@pytest.mark.parametrize("age", [16, 17])
async def test_under_18_member_cannot_open_adult_content_after_self_declaration(client, db, age):
    await _seed(db)
    member = await db.get(Member, 1)
    member.birth_date = date(date.today().year - age, 1, 1)
    await db.flush()
    headers = _from("JP")
    assert await _gate(client, 1, headers) == "underage"
    refused = await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(1) | headers)
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "ADULT_REQUIRED"
    assert (await _profile(client, 1, headers)).status_code == 403


async def test_verified_minor_is_never_opened_by_self_declaration(client, db):
    await _seed(db)
    headers = _from("US", "CA")
    refused = await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(2) | headers)
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "ADULT_REQUIRED"
    assert (await _profile(client, 2, headers)).json()["detail"]["code"] == "ADULT_REQUIRED"


async def test_blocked_us_state_and_country_lock_everyone(client, db):
    await _seed(db)
    await set_app_setting(db, "adult.blocked_countries", "DE")

    for headers in (_from("US", "TX"), _from("US", "US-UT"), _from("DE"), _from("US")):
        assert await _gate(client, 1, headers) == "blocked"
        # 본인인증 성인도 차단 지역에서는 막힌다.
        assert await _gate(client, 3, headers) == "blocked"
        denied = await _profile(client, 3, headers)
        assert denied.status_code == 403
        assert denied.json()["detail"]["code"] == "REGION_RESTRICTED"

        refused = await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(1) | headers)
        assert refused.status_code == 403
        assert refused.json()["detail"]["code"] == "REGION_RESTRICTED"


async def test_declaration_made_elsewhere_does_not_open_blocked_state(client, db):
    await _seed(db)
    declared = await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(1) | _from("US", "CA"))
    assert declared.status_code == 200
    assert await _gate(client, 1, _from("US", "TX")) == "blocked"


async def test_self_declaration_switch_off_falls_back_to_identity(client, db):
    await _seed(db)
    await set_app_setting(db, "adult.overseas_self_declare_enabled", "false")
    headers = _from("JP")
    assert await _gate(client, 1, headers) == "identity"
    refused = await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(1) | headers)
    assert refused.status_code == 409


async def test_overseas_declared_member_sees_adult_in_lists(client, db):
    """목록 필터(`viewer_sees_adult`)도 같은 판정을 쓴다 — 팔로잉 목록으로 확인."""
    await _seed(db)
    headers = _from("JP")
    follow = await client.post("/api/v1/characters/1/follow", headers=_auth(1) | headers)
    assert follow.status_code in (200, 201, 204)
    await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(1) | headers)
    follow_adult = await client.post("/api/v1/characters/2/follow", headers=_auth(1) | headers)
    assert follow_adult.status_code in (200, 201, 204)

    listed = await client.get("/api/v1/members/me/following", headers=_auth(1) | headers)
    assert listed.status_code == 200
    domestic = await client.get("/api/v1/members/me/following", headers=_auth(1) | _from("KR"))
    assert len(str(listed.json())) > len(str(domestic.json()))


async def _break(db, key: str, bad: str | None) -> None:
    """행을 지우거나(bad=None) 선언한 꼴에 맞지 않는 값으로 바꾼다."""
    if bad is None:
        await delete_app_setting(db, key)
    else:
        await set_app_setting(db, key, bad)


@pytest.mark.parametrize("bad", [None, "NOT-A-CODE"])
async def test_missing_blocked_countries_locks_overseas_and_keeps_domestic(client, db, bad):
    """차단 나라를 모르면 해외는 막는다(500 아님). 국내는 이 행을 읽지 않는다."""
    await _seed(db)
    await _break(db, "adult.blocked_countries", bad)
    headers = _from("JP")

    assert await _gate(client, 1, headers) == "blocked"
    assert await _gate(client, 3, headers) == "blocked"
    denied = await _profile(client, 3, headers)
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "REGION_RESTRICTED"
    refused = await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(1) | headers)
    assert refused.status_code == 403
    assert refused.json()["detail"]["code"] == "REGION_RESTRICTED"
    assert (await db.scalar(select(Member.adult_self_declared_at).where(Member.id == 1))) is None

    assert await _gate(client, 3, _from("KR")) is None
    assert (await _profile(client, 3, _from("KR"))).status_code == 200


@pytest.mark.parametrize("bad", [None, "NOT-A-STATE"])
async def test_missing_blocked_us_regions_locks_only_the_us(client, db, bad):
    await _seed(db)
    await _break(db, "adult.blocked_us_regions", bad)

    assert await _gate(client, 3, _from("US", "CA")) == "blocked"
    denied = await _profile(client, 3, _from("US", "CA"))
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "REGION_RESTRICTED"
    # 미국 밖 해외는 미국 주 목록을 보지 않는다.
    assert await _gate(client, 1, _from("JP")) == "self_declare"
    assert (await _profile(client, 3, _from("JP"))).status_code == 200


@pytest.mark.parametrize("bad", [None, "maybe"])
async def test_missing_self_declaration_switch_falls_back_to_identity(client, db, bad):
    """신고 스위치를 모르면 꺼짐과 같다 — 해외도 본인인증만."""
    await _seed(db)
    await _break(db, "adult.overseas_self_declare_enabled", bad)
    headers = _from("JP")

    assert await _gate(client, 1, headers) == "identity"
    denied = await _profile(client, 1, headers)
    assert denied.status_code == 403
    assert denied.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"
    refused = await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(1) | headers)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"
    assert (await db.scalar(select(Member.adult_self_declared_at).where(Member.id == 1))) is None
    # 본인인증 성인은 스위치와 무관하게 열린다.
    assert (await _profile(client, 3, headers)).status_code == 200
