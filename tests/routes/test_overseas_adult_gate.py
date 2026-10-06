"""해외 접속자의 성인 콘텐츠 자기 신고 게이트(2026-10-07).

국내(KR·헤더 없음)는 본인인증 성인만 성인 콘텐츠를 본다 — 바뀌지 않는다.
해외는 "18세 이상" 자기 신고로 열리고, 원격 설정의 차단 나라·미국 주는 누구도 못 본다.
"""

from datetime import date, datetime, timezone

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.models.character.character import Character
from app.models.member.member import Member
from app.models.member.member_identity import MemberIdentity
from app.services.auth import create_access_token
from app.services.viewer_region import parse_viewer_region
from tests.app_settings_seed import set_app_setting

WEB = {"X-Client-Platform": "web"}
SELF_DECLARE = "/api/v1/members/me/adult-self-declaration"
ORIGIN_SECRET = "origin-secret-for-tests"


@pytest.fixture(autouse=True)
def _cloudfront_secret(monkeypatch):
    """CloudFront 를 거친 요청만 국가 헤더를 믿는다 — 테스트 요청은 비밀을 함께 보낸다."""
    monkeypatch.setattr(get_settings(), "cloudfront_origin_secret", ORIGIN_SECRET)


def _auth(member_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


def _from(
    country: str | None, region: str | None = None, *, verify: str | None = ORIGIN_SECRET
) -> dict[str, str]:
    headers = dict(WEB)
    if verify is not None:
        headers["X-Origin-Verify"] = verify
    if country is not None:
        headers["CloudFront-Viewer-Country"] = country
    if region is not None:
        headers["CloudFront-Viewer-Country-Region"] = region
    return headers


async def _seed(db) -> None:
    """1: 미인증 회원, 2: 인증 미성년, 3: 인증 성인, 4: 게스트. 캐릭터 2 가 성인용."""
    db.add_all(
        [
            Member(id=1, status="active"),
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


async def test_guest_session_can_self_declare_overseas_like_identity_rule(client, db):
    await _seed(db)
    headers = _from("JP")
    assert await _gate(client, 4, headers) == "self_declare"
    declared = await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(4) | headers)
    assert declared.status_code == 200
    assert (await _profile(client, 4, headers)).status_code == 200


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


@pytest.mark.parametrize("verify", [None, "wrong-secret"])
async def test_spoofed_country_headers_without_origin_secret_fall_back_to_korea(client, db, verify):
    """ALB 에 직접 US 헤더를 적어 보내도(비밀 없음·불일치) 국내 본인인증 규칙이다."""
    await _seed(db)
    headers = _from("US", "CA", verify=verify)

    me = await client.get("/api/v1/identity/me", headers=_auth(1) | headers)
    assert me.json()["adult_gate"] == "identity"
    assert me.json()["viewer_country"] == "KR"
    refused = await client.post(SELF_DECLARE, json={"is_adult": True}, headers=_auth(1) | headers)
    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"
    assert (await _profile(client, 1, headers)).json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"


async def test_unset_origin_secret_never_trusts_country_headers(client, db, monkeypatch):
    """서버에 비밀이 설정되지 않았으면 헤더가 무엇이든 KR — 해외 판정이 꺼진다."""
    await _seed(db)
    monkeypatch.setattr(get_settings(), "cloudfront_origin_secret", "")
    headers = _from("JP", verify="")
    assert await _gate(client, 1, headers) == "identity"
    headers = _from("JP", verify="anything")
    assert await _gate(client, 1, headers) == "identity"
