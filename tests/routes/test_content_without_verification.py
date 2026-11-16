"""본인인증 요구를 해제해도 등급·인증 기록·구매 권한을 바꾸지 않는다."""

import pytest

from app.config import get_settings
from app.services.identity import get_identity
from tests.app_settings_seed import delete_app_setting, set_app_setting
from tests.routes.test_android_adult_content import (
    ANDROID, MINOR, UNVERIFIED, _auth, _ids, _seed,
)

WEB = {"X-Client-Platform": "web"}
KEY = "android.content_identity_verification_required"


@pytest.mark.parametrize("member_id", [None, UNVERIFIED])
async def test_unverified_and_anonymous_get_content_without_identity(client, db, member_id):
    await _seed(db)
    await set_app_setting(db, "android.adult_content_enabled", "true")
    await set_app_setting(db, KEY, "false")
    headers = ANDROID | (_auth(member_id) if member_id else {})
    characters = await _ids(client, "/api/v1/characters", headers)
    assert characters[2]["locked"] is False
    assert characters[2]["audience_rating"] == "ADULT"
    assert (await client.get("/api/v1/characters/2", headers=headers)).status_code == 200
    explore = await _ids(client, "/api/v1/explore", headers)
    assert explore[2]["profile_video_url"]
    shorts = await _ids(client, "/api/v1/shorts", headers, "shorts")
    for sid in (12, 21):
        assert shorts[sid]["video_url"]
        assert shorts[sid]["lock_reason"] is None
    gallery = await _ids(client, "/api/v1/characters/1/gallery", headers, "items")
    assert gallery[12]["media_urls"]
    response = await client.get("/api/v1/identity/me", headers=headers)
    if member_id is None:
        assert response.status_code == 401
    else:
        status = response.json()
        assert status["adult_gate"] is None
        assert status["verified"] is False and status["is_adult"] is False
        assert status["birth_date"] is None and status["verified_at"] is None
    assert await get_identity(db, UNVERIFIED) is None


async def test_paid_content_stays_locked(client, db, monkeypatch):
    await _seed(db)
    await set_app_setting(db, "android.adult_content_enabled", "true")
    await set_app_setting(db, KEY, "false")
    monkeypatch.setattr(get_settings(), "admin_api_token", "test-content-admin")
    response = await client.patch(
        "/api/v1/admin/content/shorts/12", json={"is_paid": True, "credit_price": 40},
        headers={"X-Admin-Token": "test-content-admin"},
    )
    assert response.status_code == 200
    shorts = await _ids(client, "/api/v1/shorts", ANDROID | _auth(UNVERIFIED), "shorts")
    assert shorts[12]["locked"] is True
    assert shorts[12]["video_url"] is None
    assert shorts[12]["unlock_cost"] == 40
    assert shorts[12]["lock_reason"] is None  # 본인인증 사유 없이 구매 잠금만 남는다.


async def test_verified_minor_stays_blocked(client, db):
    await _seed(db)
    await set_app_setting(db, "android.adult_content_enabled", "true")
    await set_app_setting(db, KEY, "false")
    response = await client.get("/api/v1/characters/2", headers=ANDROID | _auth(MINOR))
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "ADULT_REQUIRED"


async def test_region_restrictions_stay_in_force(client, db):
    await _seed(db)
    await set_app_setting(db, "android.adult_content_enabled", "true")
    await set_app_setting(db, KEY, "false")
    await set_app_setting(db, "adult.blocked_countries", "JP")
    response = await client.get(
        "/api/v1/characters/2", headers=ANDROID | {"CloudFront-Viewer-Country": "JP"},
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "REGION_RESTRICTED"


@pytest.mark.parametrize("value", [None, "broken", "true"])
async def test_missing_invalid_or_enabled_setting_keeps_verification(client, db, value):
    await _seed(db)
    await set_app_setting(db, "android.adult_content_enabled", "true")
    if value is None:
        await delete_app_setting(db, KEY)
    else:
        await set_app_setting(db, KEY, value)
    response = await client.get("/api/v1/characters/2", headers=ANDROID | _auth(UNVERIFIED))
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"


@pytest.mark.parametrize("platform", [WEB, ANDROID, {"X-Client-Platform": "ios"}])
async def test_anonymous_identity_keeps_required_login(client, db, platform):
    await _seed(db)
    response = await client.get("/api/v1/identity/me", headers=platform)
    assert response.status_code == 401


@pytest.mark.parametrize("platform,expected", [(WEB, "IDENTITY_VERIFICATION_REQUIRED"), ({"X-Client-Platform": "ios"}, "PLATFORM_RESTRICTED")])
@pytest.mark.parametrize("member_id", [None, UNVERIFIED])
async def test_android_setting_does_not_relax_web_or_ios(client, db, platform, expected, member_id):
    await _seed(db)
    await set_app_setting(db, "android.adult_content_enabled", "true")
    await set_app_setting(db, KEY, "false")
    response = await client.get("/api/v1/characters/2", headers=platform | (_auth(member_id) if member_id else {}))
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == expected


async def test_background_device_viewer_uses_android_policy(client, db):
    from app.services.content_access import _adult_denial
    from app.services.viewer import Viewer
    from app.services.viewer_region import parse_viewer_region

    await _seed(db)
    await set_app_setting(db, KEY, "false")
    region = parse_viewer_region("KR", None)
    assert await _adult_denial(db, UNVERIFIED, viewer=Viewer("android", region)) is None
    denial = await _adult_denial(db, UNVERIFIED, viewer=Viewer("web", region))
    assert denial.code == "IDENTITY_VERIFICATION_REQUIRED"
