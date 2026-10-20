"""iOS(헤더 없음 포함)에는 media.app_hidden 파일을 보내지 않는다 — App Store 1.1.4 연장 심사.

성인 등급과 다른 축이다. 웹·안드로이드는 누구에게나 그대로 받는다(인증 요구 없음). 같은 표시 하나로
단계 사진·단계 영상·만남 전 이야기·갤러리·숏츠·행동에서 함께 빠진다.
"""

from sqlalchemy import select, update

from app.models.character.character import Character
from app.models.character.character_media import CharacterMedia, ProfileUsage
from app.models.character.character_stage import CharacterStage
from app.models.character.character_stage_intro_panel import CharacterStageIntroPanel
from app.models.gallery.gallery import Gallery
from app.models.gallery.gallery_media import GalleryMedia
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.shorts.shorts import Shorts
from tests.routes.test_public_character_assets import _seed_action

WEB = {"X-Client-Platform": "web"}
APP_HEADERS = ({}, {"X-Client-Platform": "ios"})
#: 숨김 파일을 그대로 받는 쪽 — 웹과 안드로이드(헤더 없는 구버전은 OkHttp User-Agent).
FULL_HEADERS = (WEB, {"X-Client-Platform": "android"}, {"User-Agent": "okhttp/4.12.0"})


async def _media(db, key: str, *, hidden: bool = False, media_type: str = "image") -> int:
    m = Media(media_type=media_type, status="ready", app_hidden=hidden)
    db.add(m)
    await db.flush()
    db.add(FileStore(media_id=m.id, variant_type="original", key=key, size_byte=1))
    await db.flush()
    return m.id


async def _stage_slot(db, cid: int, stage_id: int, usage: str, key: str, *, hidden: bool) -> None:
    mid = await _media(db, key, hidden=hidden, media_type="video")
    db.add(CharacterMedia(character_id=cid, media_id=mid, usage_type=usage, content_order=0, character_stage_id=stage_id))
    await db.flush()


async def test_profile_drops_hidden_stage_media_and_photo_panels_for_ios_only(client, db, add_call_stage_catalog):
    db.add(Character(id=1, name="Seoyeon", handle="seoyeon"))
    await db.flush()
    await add_call_stage_catalog(1, stages=((1, "relationship", "알아가는 중"), (2, "relationship", "썸타는 중")))
    s1, s2 = [
        await db.scalar(select(CharacterStage.id).where(CharacterStage.character_id == 1, CharacterStage.stage_no == n))
        for n in (1, 2)
    ]
    await _stage_slot(db, 1, s1, ProfileUsage.STAGE_PHOTO, "api-svc/protected/characters/1/okphoto/original.png", hidden=False)
    await _stage_slot(db, 1, s2, ProfileUsage.STAGE_PHOTO, "api-svc/protected/characters/1/badphoto/original.png", hidden=True)
    await _stage_slot(db, 1, s2, ProfileUsage.STAGE_PREVIEW, "api-svc/protected/characters/1/badpreview/original.mp4", hidden=True)
    await _stage_slot(db, 1, s2, ProfileUsage.STAGE_SUCCESS, "api-svc/protected/characters/1/badsuccess/original.mp4", hidden=True)
    ok_img = await _media(db, "api-svc/public/characters/1/okpanel/original.png")
    bad_img = await _media(db, "api-svc/public/characters/1/badpanel/original.png", hidden=True)
    db.add_all([
        CharacterStageIntroPanel(character_stage_id=s2, panel_no=1, panel_type="MONOLOGUE", text="그날"),
        CharacterStageIntroPanel(character_stage_id=s2, panel_no=2, panel_type="PHOTO", image_url="a", image_media_id=bad_img),
        CharacterStageIntroPanel(character_stage_id=s2, panel_no=3, panel_type="PHOTO", image_url="b", image_media_id=ok_img),
    ])
    await db.flush()

    for headers in APP_HEADERS:
        body = (await client.get("/api/v1/characters/1", headers=headers)).json()
        assert "bad" not in str(body), headers
        assert body["stage_photo_urls"]["1"].endswith("okphoto/original.png")
        assert "2" not in body["stage_photo_urls"]
        assert "2" not in body["stage_preview_urls"] and "2" not in body["stage_success_urls"]
        stage2 = next(s for s in body["stages"] if s["index"] == 2)
        # 사진 칸째 빠진다 — 빈 칸(이미지 null)으로 남기지 않는다.
        assert [p["no"] for p in stage2["intro_panels"]] == [1, 3]

    for headers in FULL_HEADERS:
        web = (await client.get("/api/v1/characters/1", headers=headers)).json()
        assert web["stage_photo_urls"]["2"].endswith("badphoto/original.png"), headers
        assert web["stage_success_urls"]["2"].endswith("badsuccess/original.mp4")
        stage2 = next(s for s in web["stages"] if s["index"] == 2)
        assert [p["no"] for p in stage2["intro_panels"]] == [1, 2, 3]


async def test_gallery_and_shorts_drop_items_with_hidden_files_for_ios_only(client, db):
    db.add(Character(id=1, name="Jian", is_active=True))
    await db.flush()
    ok = await _media(db, "api-svc/protected/characters/1/okpost/original.mp4", media_type="video")
    bad = await _media(db, "api-svc/protected/characters/1/badpost/original.mp4", hidden=True, media_type="video")
    db.add_all([
        Gallery(id=10, character_id=1), Gallery(id=11, character_id=1),
        Shorts(id=20, character_id=1, media_id=ok), Shorts(id=21, character_id=1, media_id=bad),
    ])
    await db.flush()
    db.add_all([GalleryMedia(gallery_id=10, media_id=ok, content_order=0), GalleryMedia(gallery_id=11, media_id=bad, content_order=0)])
    await db.flush()

    for headers in APP_HEADERS:
        gallery = (await client.get("/api/v1/characters/1/gallery", headers=headers)).json()
        assert [g["id"] for g in gallery["items"]] == [10], headers
        shorts = (await client.get("/api/v1/shorts", headers=headers)).json()
        assert [s["id"] for s in shorts["shorts"]] == [20], headers

    for headers in FULL_HEADERS:
        gallery = (await client.get("/api/v1/characters/1/gallery", headers=headers)).json()
        assert sorted(g["id"] for g in gallery["items"]) == [10, 11], headers
        shorts = (await client.get("/api/v1/shorts?character_id=1", headers=headers)).json()
        assert sorted(s["id"] for s in shorts["shorts"]) == [20, 21], headers


async def test_actions_drop_hidden_files_for_ios_only(client, db):
    """특별행동은 iOS 만 숨김 파일을 뺀다. 안드로이드는 웹과 같다."""
    db.add(Character(id=1, name="Seoyeon"))
    await db.flush()
    await _seed_action(db, 1, "하트 뿅")
    kiss = await _seed_action(db, 1, "뽀뽀")
    await db.execute(update(Media).where(Media.id == kiss.media_id).values(app_hidden=True))
    await db.flush()

    for headers in ({}, {"X-Client-Platform": "ios"}):
        body = (await client.get("/api/v1/characters/1/actions", headers=headers)).json()
        assert [a["label"] for a in body["actions"]] == ["하트 뿅"], headers
        sheet = (await client.get("/api/v1/characters/1/special-clips?stage=1", headers=headers)).json()
        assert "뽀뽀" not in [a["label"] for a in sheet["actions"]]

    for headers in (WEB, {"X-Client-Platform": "android"}, {"User-Agent": "okhttp/4.12.0"}):
        body = (await client.get("/api/v1/characters/1/actions", headers=headers)).json()
        assert sorted(a["label"] for a in body["actions"]) == ["뽀뽀", "하트 뿅"], headers
        sheet = (await client.get("/api/v1/characters/1/special-clips?stage=1", headers=headers)).json()
        assert "뽀뽀" in [a["label"] for a in sheet["actions"]], headers


async def test_stage_result_video_skips_hidden_file_for_ios_only(db):
    from app.services.character.media import stage_result_video_url
    from app.services.client_platform import set_client_platform

    db.add(Character(id=1, name="Haeun"))
    db.add(CharacterStage(character_id=1, stage_no=2, mode="MISSION", entry_relationship_stage="STRANGER", turn_limit=10))
    await db.flush()
    s2 = await db.scalar(select(CharacterStage.id).where(CharacterStage.character_id == 1))
    await _stage_slot(db, 1, s2, ProfileUsage.STAGE_SUCCESS, "api-svc/protected/characters/1/badsuccess/original.mp4", hidden=True)

    set_client_platform("")
    assert await stage_result_video_url(db, 1, stage=2, cleared=True) is None
    try:
        for platform in ("web", "android"):
            set_client_platform(platform)
            assert (await stage_result_video_url(db, 1, stage=2, cleared=True)).endswith("badsuccess/original.mp4")
    finally:
        set_client_platform("")

