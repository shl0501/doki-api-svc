"""안드로이드 성인 콘텐츠 스위치(`android.adult_content_enabled`, 2026-10-21).

켜지면 안드로이드는 성인 축에서 웹과 같다 — 성인 캐릭터·쇼츠·게시글이 목록에 실리고, 본인인증
성인이 아니면 잠긴 채(원본 주소 없이) 간다. 꺼져 있거나 iOS 면 오늘과 같다.
"""

from datetime import date, datetime, timezone

import pytest

from app.models.character.character import Character
from app.models.character.character_media import CharacterMedia
from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.member.member import Member
from app.models.member.member_identity import MemberIdentity
from app.models.shorts.shorts import Shorts
from app.services.auth import create_access_token
from tests.app_settings_seed import set_app_setting

ANDROID = {"X-Client-Platform": "android"}
IOS = {"X-Client-Platform": "ios"}

UNVERIFIED, MINOR, ADULT = 1, 2, 3


def _auth(member_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _media(db, media_id: int, prefix: str, media_type: str = "video") -> None:
    db.add(Media(id=media_id, media_type=media_type, status="ready"))
    await db.flush()
    ext = "mp4" if media_type == "video" else "png"
    db.add_all(
        [
            FileStore(media_id=media_id, variant_type="original", key=f"{prefix}/original.{ext}", size_byte=1),
            FileStore(media_id=media_id, variant_type="thumb", key=f"{prefix}/original_thumb.jpg", size_byte=1),
            FileStore(media_id=media_id, variant_type="thumb_blur", key=f"{prefix}/thumb_blur.jpg", size_byte=1),
        ]
    )
    await db.flush()


async def _seed(db) -> None:
    db.add_all([Member(id=i, status="active") for i in (UNVERIFIED, MINOR, ADULT)])
    await db.flush()
    now = datetime.now(timezone.utc)
    db.add_all(
        [
            MemberIdentity(member_id=MINOR, identity_verification_id="iv-minor", birth_date=date(2012, 1, 1), verified_at=now),
            MemberIdentity(member_id=ADULT, identity_verification_id="iv-adult", birth_date=date(1995, 1, 1), verified_at=now),
        ]
    )
    db.add_all(
        [
            Character(id=1, name="전체", handle="all", is_active=True, audience_rating="ALL"),
            Character(id=2, name="성인", handle="adult", is_active=True, audience_rating="ADULT"),
        ]
    )
    await db.flush()
    # 두 캐릭터 모두 탐색 영상 + 프로필 사진(축소본 포함).
    for cid in (1, 2):
        await _media(db, 100 + cid, f"c/{cid}/explore")
        await _media(db, 200 + cid, f"c/{cid}/photo", media_type="image")
        db.add(CharacterMedia(character_id=cid, media_id=100 + cid, usage_type="explore_video", content_order=0))
        db.add(CharacterMedia(character_id=cid, media_id=200 + cid, usage_type="profile_photo", content_order=0))
    # 쇼츠·게시글: 전체 캐릭터의 전체/성인 편, 성인 캐릭터의 전체 편.
    for media_id, cid, rating in ((11, 1, "ALL"), (12, 1, "ADULT"), (21, 2, "ALL")):
        await _media(db, media_id, f"c/{cid}/g/{media_id}")
        db.add(Shorts(id=media_id, character_id=cid, media_id=media_id, audience_rating=rating))
        db.add(Gallery(id=media_id, character_id=cid, audience_rating=rating))
        await db.flush()
        db.add(GalleryMedia(gallery_id=media_id, media_id=media_id, content_order=0))
    await db.flush()


async def _ids(client, path, headers, key="characters"):
    response = await client.get(path, headers=headers)
    assert response.status_code == 200, response.text
    return {row["id"]: row for row in response.json()[key]}


@pytest.mark.parametrize("member_id", [UNVERIFIED, ADULT])
async def test_android_switch_off_keeps_todays_app_behavior(client, db, member_id):
    await _seed(db)
    headers = _auth(member_id) | ANDROID

    assert set(await _ids(client, "/api/v1/characters", headers)) == {1}
    assert set(await _ids(client, "/api/v1/explore", headers)) == {1}
    assert set(await _ids(client, "/api/v1/shorts", headers, "shorts")) == {11}
    assert set(await _ids(client, "/api/v1/characters/1/gallery", headers, "items")) == {11}
    profile = await client.get("/api/v1/characters/2", headers=headers)
    assert profile.status_code == 403
    assert profile.json()["detail"]["code"] == "PLATFORM_RESTRICTED"


async def test_android_switch_on_lists_adult_locked_for_unverified(client, db):
    await _seed(db)
    await set_app_setting(db, "android.adult_content_enabled", "true")
    headers = _auth(UNVERIFIED) | ANDROID

    characters = await _ids(client, "/api/v1/characters", headers)
    assert set(characters) == {1, 2}
    assert characters[2]["locked"] is True
    assert characters[2]["lock_reason"] == "identity_verification_required"
    assert characters[1]["locked"] is False and characters[1]["lock_reason"] is None
    assert "original_thumb" in characters[2]["profile_photo_url"]

    explore = await _ids(client, "/api/v1/explore", headers)
    locked = explore[2]
    assert locked["locked"] is True
    assert locked["lock_reason"] == "identity_verification_required"
    # 잠긴 카드에는 영상·원본이 없고 얼굴 축소본만 있다.
    assert locked["profile_video_url"] is None
    assert locked["variants"] == {}
    assert "original_thumb" in locked["profile_photo_url"]
    assert "original_thumb" in locked["profile_photo_thumbnail_url"]
    assert explore[1]["profile_video_url"]

    # 성인 캐릭터의 편과 전체 캐릭터의 성인 편은 잠긴 채 실린다 — 원본 없이 흐린 사본만.
    shorts = await _ids(client, "/api/v1/shorts", headers, "shorts")
    assert set(shorts) == {11, 12, 21}
    for sid in (12, 21):
        assert shorts[sid]["audience_rating"] == "ADULT"
        assert shorts[sid]["lock_reason"] == "identity_verification_required"
        assert shorts[sid]["video_url"] is None and shorts[sid]["variants"] == {}
        assert "thumb_blur" in shorts[sid]["thumbnail_url"]
    assert shorts[11]["lock_reason"] is None and shorts[11]["video_url"]

    gallery = await _ids(client, "/api/v1/characters/1/gallery", headers, "items")
    assert set(gallery) == {11, 12}
    assert gallery[12]["lock_reason"] == "identity_verification_required"
    assert gallery[12]["media_urls"] == []
    assert all("thumb_blur" in u for u in gallery[12]["thumb_urls"])

    # 성인 캐릭터의 프로필·갤러리·통화는 같은 코드로 403.
    for response in (
        await client.get("/api/v1/characters/2", headers=headers),
        await client.get("/api/v1/characters/2/gallery", headers=headers),
        await client.get("/api/v1/characters/2/call-clips", headers=headers),
        await client.post("/api/v1/conversations/2/calls", headers=headers),
    ):
        assert response.status_code == 403, response.text
        assert response.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"


async def test_android_switch_on_minor_gets_adult_required(client, db):
    await _seed(db)
    await set_app_setting(db, "android.adult_content_enabled", "true")
    headers = _auth(MINOR) | ANDROID

    characters = await _ids(client, "/api/v1/characters", headers)
    assert characters[2]["lock_reason"] == "adult_required"
    profile = await client.get("/api/v1/characters/2", headers=headers)
    assert profile.status_code == 403
    assert profile.json()["detail"]["code"] == "ADULT_REQUIRED"


async def test_android_switch_on_opens_for_verified_adult(client, db):
    await _seed(db)
    await set_app_setting(db, "android.adult_content_enabled", "true")
    headers = _auth(ADULT) | ANDROID

    characters = await _ids(client, "/api/v1/characters", headers)
    assert characters[2]["locked"] is False and characters[2]["lock_reason"] is None
    explore = await _ids(client, "/api/v1/explore", headers)
    assert explore[2]["profile_video_url"] and explore[2]["locked"] is False

    profile = await client.get("/api/v1/characters/2", headers=headers)
    assert profile.status_code == 200
    shorts = await _ids(client, "/api/v1/shorts", headers, "shorts")
    assert shorts[21]["video_url"] and shorts[21]["lock_reason"] is None
    assert shorts[12]["video_url"] and shorts[12]["lock_reason"] is None
    gallery = await _ids(client, "/api/v1/characters/2/gallery", headers, "items")
    assert gallery[21]["media_urls"] and gallery[21]["lock_reason"] is None


@pytest.mark.parametrize("member_id", [UNVERIFIED, ADULT])
async def test_ios_is_unchanged_when_android_switch_is_on(client, db, member_id):
    await _seed(db)
    await set_app_setting(db, "android.adult_content_enabled", "true")
    for headers in (_auth(member_id) | IOS, _auth(member_id)):
        assert set(await _ids(client, "/api/v1/characters", headers)) == {1}
        assert set(await _ids(client, "/api/v1/explore", headers)) == {1}
        assert set(await _ids(client, "/api/v1/shorts", headers, "shorts")) == {11}
        assert set(await _ids(client, "/api/v1/characters/1/gallery", headers, "items")) == {11}
        profile = await client.get("/api/v1/characters/2", headers=headers)
        assert profile.status_code == 403
        assert profile.json()["detail"]["code"] == "PLATFORM_RESTRICTED"


async def test_android_lists_inactive_and_hidden_rules_like_web(client, db):
    """`android.all_characters_enabled`: 켜지 않은 캐릭터·탐색 영상 없는 캐릭터도 웹처럼 싣는다.
    `character.hidden_ids` 는 웹처럼 뺀다. iOS 는 그대로. 끄면 안드로이드도 예전대로."""
    await _seed(db)
    db.add(Character(id=5, name="새 캐릭터", handle="new", is_active=False, call_enabled=False))
    db.add(Character(id=6, name="내린 캐릭터", handle="down", is_active=False))
    await db.flush()
    await set_app_setting(db, "character.hidden_ids", "6")

    for path in ("/api/v1/characters", "/api/v1/explore"):
        assert set(await _ids(client, path, ANDROID)) == {1, 5}
        assert set(await _ids(client, path, IOS)) == {1}
    chapters = await client.get("/api/v1/characters/5/chapters", headers=ANDROID)
    assert chapters.status_code == 200
    assert (await client.get("/api/v1/characters/5/chapters", headers=IOS)).status_code == 404

    await set_app_setting(db, "android.all_characters_enabled", "false")
    for path in ("/api/v1/characters", "/api/v1/explore"):
        assert set(await _ids(client, path, ANDROID)) == {1}
    assert (await client.get("/api/v1/characters/5/chapters", headers=ANDROID)).status_code == 404
