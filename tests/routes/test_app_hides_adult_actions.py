"""iOS(헤더 없음 포함)에는 성인·스페셜 특별행동을 잠금으로도 보내지 않는다 — App Store 심사.

예전에는 성인 클립을 `lock_reason=platform_restricted` 로 잠가 내려 보냈고, 앱은
19+ 배지를 단 카드를 그렸다. 이제 iOS 응답에서는 항목 자체가 빠진다. 웹과 안드로이드는
그대로 받는다 — 안드로이드는 2026-10-13 부터 특별행동을 웹과 같게 받는다.
"""

import json

from tests.app_settings_seed import set_app_setting
from tests.routes.test_public_character_assets import (
    WEB,
    _seed_action,
    _seed_character,
    _seed_clip,
)

IOS_HEADERS = ({}, {"X-Client-Platform": "ios"})
ANDROID_HEADERS = ({"X-Client-Platform": "android"}, {"User-Agent": "okhttp/4.12.0"})


async def _seed_mixed(db, cid):
    await _seed_character(db, cid=cid)
    await _seed_clip(
        db, cid, "aegyo_bbuing", play_type="followup", title="뽅뽅 애교",
        status="live", audience_rating="ALL", action_category="aegyo",
    )
    await _seed_clip(
        db, cid, "strap_slip", play_type="followup", title="성인 클립",
        status="live", access_tier="paid", audience_rating="ADULT",
        action_category="private",
    )
    await _seed_action(db, cid, "하트 뿅", audience_rating="ALL", action_category="aegyo")
    await _seed_action(
        db, cid, "끈 내리기", access_tier="paid", audience_rating="ADULT",
        action_category="private",
    )


async def test_special_clips_drop_adult_items_for_ios(client, db):
    cid = 701
    await _seed_mixed(db, cid)

    for headers in IOS_HEADERS:
        response = await client.get(
            f"/api/v1/characters/{cid}/special-clips?stage=1", headers=headers
        )
        assert response.status_code == 200
        body = response.json()
        labels = sorted(a["label"] for a in body["actions"])
        assert labels == ["뽅뽅 애교", "하트 뿅"], headers
        assert body["count"] == 2
        assert all(a["audience_rating"] != "ADULT" for a in body["actions"])
        assert all(a["lock_reason"] != "platform_restricted" for a in body["actions"])
        assert all(a["action_category"] != "private" for a in body["actions"])


async def test_special_clips_list_adult_items_for_android_but_keep_them_web_only(client, db):
    cid = 707
    await _seed_mixed(db, cid)

    for headers in ANDROID_HEADERS:
        response = await client.get(
            f"/api/v1/characters/{cid}/special-clips?stage=1", headers=headers
        )
        assert response.status_code == 200
        by_label = {a["label"]: a for a in response.json()["actions"]}
        assert set(by_label) == {"뽅뽅 애교", "성인 클립", "하트 뿅", "끈 내리기"}, headers
        for label in ("성인 클립", "끈 내리기"):
            # 성인 등급 소비는 여전히 웹 전용이다 — 잠금으로 내려가고 주소가 없다.
            assert by_label[label]["locked"] is True
            assert by_label[label]["lock_reason"] == "platform_restricted"
            assert by_label[label]["url"] is None


async def test_special_clips_keep_adult_items_locked_for_web(client, db):
    cid = 702
    await _seed_mixed(db, cid)

    response = await client.get(
        f"/api/v1/characters/{cid}/special-clips?stage=1", headers=WEB
    )
    assert response.status_code == 200
    by_label = {a["label"]: a for a in response.json()["actions"]}
    assert set(by_label) == {"뽅뽅 애교", "성인 클립", "하트 뿅", "끈 내리기"}
    for label in ("성인 클립", "끈 내리기"):
        item = by_label[label]
        assert item["audience_rating"] == "ADULT"
        assert item["locked"] is True
        # 웹 익명 방문자는 본인인증 안내를 받는다(플랫폼 제한이 아니다).
        assert item["lock_reason"] == "identity_verification_required"
        assert item["url"] is None


async def test_legacy_actions_drop_adult_items_for_ios_only(client, db):
    cid = 703
    await _seed_mixed(db, cid)

    app_body = (await client.get(f"/api/v1/characters/{cid}/actions")).json()
    assert [a["label"] for a in app_body["actions"]] == ["하트 뿅"]
    assert app_body["count"] == 1

    for headers in (WEB, *ANDROID_HEADERS):
        body = (await client.get(f"/api/v1/characters/{cid}/actions", headers=headers)).json()
        assert sorted(a["label"] for a in body["actions"]) == ["끈 내리기", "하트 뿅"], headers


_CATEGORIES = [
    {"id": "aegyo", "title": {"ko": "애교"}},
    {"id": "touch", "title": {"ko": "장난"}},
    {"id": "private", "title": {"ko": "스페셜"}},
]


async def test_app_config_keeps_fourth_tab_for_ios_without_exposing_its_items(client, db):
    await set_app_setting(db, "action.categories", json.dumps(_CATEGORIES, ensure_ascii=False))
    await _seed_mixed(db, 704)  # private 탭에는 성인 항목뿐이다

    app_tabs = json.loads((await client.get("/api/v1/app/config")).json()["action.categories"])
    assert [c["id"] for c in app_tabs] == ["aegyo", "touch", "private"]

    for headers in (WEB, *ANDROID_HEADERS):
        tabs = json.loads(
            (await client.get("/api/v1/app/config", headers=headers)).json()["action.categories"]
        )
        assert [c["id"] for c in tabs] == ["aegyo", "touch", "private"], headers


async def test_app_config_keeps_private_tab_even_with_all_rated_items(client, db):
    await set_app_setting(db, "action.categories", json.dumps(_CATEGORIES, ensure_ascii=False))
    await _seed_character(db, cid=705)
    await _seed_action(db, 705, "윙크", audience_rating="ALL", action_category="private")

    app_tabs = json.loads((await client.get("/api/v1/app/config")).json()["action.categories"])
    assert [c["id"] for c in app_tabs] == ["aegyo", "touch", "private"]


async def test_private_items_are_dropped_for_ios_even_when_all_rated(client, db):
    """스페셜(private) 분류는 등급이 전체 이용가여도 iOS 에 보내지 않는다. 웹·안드로이드는 받는다."""
    cid = 706
    await _seed_character(db, cid=cid)
    await _seed_clip(
        db, cid, "aegyo_bbuing", play_type="followup", title="뽅뽅 애교",
        status="live", audience_rating="ALL", action_category="aegyo",
    )
    await _seed_clip(
        db, cid, "private_wink", play_type="followup", title="스페셜 윙크",
        status="live", audience_rating="ALL", action_category="private",
    )
    await _seed_action(db, cid, "하트 뿅", audience_rating="ALL", action_category="aegyo")
    await _seed_action(db, cid, "스페셜 포즈", audience_rating="ALL", action_category="private")

    for headers in IOS_HEADERS:
        clips = (
            await client.get(f"/api/v1/characters/{cid}/special-clips?stage=1", headers=headers)
        ).json()
        assert sorted(a["label"] for a in clips["actions"]) == ["뽅뽅 애교", "하트 뿅"]
        actions = (await client.get(f"/api/v1/characters/{cid}/actions", headers=headers)).json()
        assert [a["label"] for a in actions["actions"]] == ["하트 뿅"]

    for headers in (WEB, *ANDROID_HEADERS):
        clips = (
            await client.get(f"/api/v1/characters/{cid}/special-clips?stage=1", headers=headers)
        ).json()
        assert sorted(a["label"] for a in clips["actions"]) == [
            "뽅뽅 애교", "스페셜 윙크", "스페셜 포즈", "하트 뿅",
        ], headers
