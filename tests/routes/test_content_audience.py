from datetime import date, datetime, timezone

from app.models.character.character import Character
from app.models.gallery.gallery import Gallery
from app.models.media.media import Media
from app.models.member.member import Member
from app.models.member.member_identity import MemberIdentity
from app.models.shorts.shorts import Shorts
from app.services.auth import create_access_token

#: 성인 콘텐츠를 받을 수 있는 유일한 플랫폼 표식. 앱·구버전·심사 빌드는 안 보낸다.
WEB = {"X-Client-Platform": "web"}


def _auth(member_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _seed_viewers(db) -> None:
    db.add_all(
        [
            Member(id=1, status="active"),
            Member(id=2, status="active"),
            Member(id=3, status="active"),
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
        ]
    )
    db.add_all(
        [
            Character(
                id=1,
                name="전체 이용가",
                handle="all",
                is_active=True,
                audience_rating="ALL",
            ),
            Character(
                id=2,
                name="성인용",
                handle="adult",
                is_active=True,
                audience_rating="ADULT",
            ),
        ]
    )
    await db.flush()


async def _seed_rated_items(db) -> None:
    """전체 이용가 캐릭터(1)에 공개 한 편 + 성인용 한 편씩 — 항목 단위 등급."""
    db.add_all(
        [
            Media(id=11, media_type="video", status="ready"),
            Media(id=12, media_type="video", status="ready"),
        ]
    )
    await db.flush()
    db.add_all(
        [
            Shorts(id=11, character_id=1, media_id=11, audience_rating="ALL"),
            Shorts(id=12, character_id=1, media_id=12, audience_rating="ADULT"),
            Gallery(id=11, character_id=1, audience_rating="ALL"),
            Gallery(id=12, character_id=1, audience_rating="ADULT"),
        ]
    )
    await db.flush()


async def test_character_list_shows_adult_with_rating_to_all_web_viewers(client, db):
    """웹은 인증 전에도 성인 캐릭터를 목록에 내려 준다 — 클라이언트가
    audience_rating 을 보고 흐림 + 성인인증 안내를 그린다. 소비는 별도 게이트."""
    await _seed_viewers(db)

    anonymous = await client.get("/api/v1/characters", headers=WEB)
    unverified = await client.get("/api/v1/characters", headers=_auth(1) | WEB)
    minor = await client.get("/api/v1/characters", headers=_auth(2) | WEB)
    adult = await client.get("/api/v1/characters", headers=_auth(3) | WEB)

    for response in (anonymous, unverified, minor, adult):
        assert [row["id"] for row in response.json()["characters"]] == [1, 2]
        assert response.json()["characters"][1]["audience_rating"] == "ADULT"


async def test_character_list_never_shows_adult_to_app_clients(client, db):
    """앱(헤더 없음·web 아님)은 인증 성인이어도 성인 캐릭터를 못 본다 — 1.1.4 축."""
    await _seed_viewers(db)

    no_header = await client.get("/api/v1/characters", headers=_auth(3))
    ios = await client.get(
        "/api/v1/characters", headers=_auth(3) | {"X-Client-Platform": "ios"}
    )

    assert [row["id"] for row in no_header.json()["characters"]] == [1]
    assert [row["id"] for row in ios.json()["characters"]] == [1]


async def test_direct_adult_profile_explains_verification_and_age_failures(client, db):
    await _seed_viewers(db)

    anonymous = await client.get("/api/v1/characters/2", headers=WEB)
    unverified = await client.get("/api/v1/characters/2", headers=_auth(1) | WEB)
    minor = await client.get("/api/v1/characters/2", headers=_auth(2) | WEB)
    adult = await client.get("/api/v1/characters/2", headers=_auth(3) | WEB)
    app_adult = await client.get("/api/v1/characters/2", headers=_auth(3))

    assert anonymous.status_code == 403
    assert anonymous.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"
    assert unverified.status_code == 403
    assert unverified.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"
    assert minor.status_code == 403
    assert minor.json()["detail"]["code"] == "ADULT_REQUIRED"
    assert adult.status_code == 200
    assert adult.json()["audience_rating"] == "ADULT"
    # 앱은 인증 성인이어도 플랫폼에서 막힌다 — 인증을 청하지 않는 별도 코드.
    assert app_adult.status_code == 403
    assert app_adult.json()["detail"]["code"] == "PLATFORM_RESTRICTED"


async def test_item_rating_hides_individual_posts_from_app_but_lists_on_web(client, db):
    """항목 단위 성인 편은 앱 목록에서만 빠진다. 웹은 인증 여부와 무관하게
    등급과 함께 내려 준다 — 흐림 처리는 클라이언트 몫이다."""
    await _seed_viewers(db)
    await _seed_rated_items(db)

    app_shorts = await client.get("/api/v1/shorts", headers=_auth(3))
    web_shorts = await client.get("/api/v1/shorts", headers=_auth(3) | WEB)
    web_unverified_shorts = await client.get("/api/v1/shorts", headers=_auth(1) | WEB)
    app_gallery = await client.get("/api/v1/characters/1/gallery", headers=_auth(3))
    web_gallery = await client.get(
        "/api/v1/characters/1/gallery", headers=_auth(3) | WEB
    )
    web_unverified_gallery = await client.get(
        "/api/v1/characters/1/gallery", headers=_auth(1) | WEB
    )

    assert [row["id"] for row in app_shorts.json()["shorts"]] == [11]
    assert sorted(row["id"] for row in web_shorts.json()["shorts"]) == [11, 12]
    assert sorted(row["id"] for row in web_unverified_shorts.json()["shorts"]) == [11, 12]
    assert [row["id"] for row in app_gallery.json()["items"]] == [11]
    assert sorted(row["id"] for row in web_gallery.json()["items"]) == [11, 12]
    assert sorted(row["id"] for row in web_unverified_gallery.json()["items"]) == [11, 12]


async def _seed_rated_media_files(db) -> None:
    """등급이 붙은 편에 실제 파일을 단다 — 원본 주소가 나가는지 보려면 주소가 있어야 한다."""
    from app.models.gallery.gallery_media import GalleryMedia
    from app.models.media.file_store import FileStore

    for media_id in (11, 12):
        db.add(FileStore(media_id=media_id, variant_type="original", key=f"c/1/g/{media_id}/original.mp4", size_byte=1))
        db.add(FileStore(media_id=media_id, variant_type="thumb", key=f"c/1/g/{media_id}/original_thumb.jpg", size_byte=1))
        db.add(FileStore(media_id=media_id, variant_type="thumb_blur", key=f"c/1/g/{media_id}/thumb_blur.jpg", size_byte=1))
        db.add(GalleryMedia(gallery_id=media_id, media_id=media_id, content_order=0))
    await db.flush()


async def test_web_is_told_the_item_rating_so_it_can_blur(client, db):
    """전체 이용가 캐릭터의 성인용 편. 웹이 흐리려면 **편의 등급**을 받아야 한다.

    예전에는 게시글은 등급을 아예 안 보냈고 숏츠는 캐릭터 등급(ALL)을 보냈다 —
    웹이 흐리지 못해서 인증 전의 방문자가 그대로 봤다.
    """
    await _seed_viewers(db)
    await _seed_rated_items(db)
    await _seed_rated_media_files(db)

    shorts = {row["id"]: row for row in (await client.get("/api/v1/shorts", headers=_auth(1) | WEB)).json()["shorts"]}
    gallery = {row["id"]: row for row in (await client.get("/api/v1/characters/1/gallery", headers=_auth(1) | WEB)).json()["items"]}

    assert (shorts[11]["audience_rating"], shorts[12]["audience_rating"]) == ("ALL", "ADULT")
    assert (gallery[11]["audience_rating"], gallery[12]["audience_rating"]) == ("ALL", "ADULT")


async def test_adult_item_original_is_withheld_until_the_viewer_is_a_verified_adult(client, db):
    await _seed_viewers(db)
    await _seed_rated_items(db)
    await _seed_rated_media_files(db)

    async def fetch(headers):
        shorts = {row["id"]: row for row in (await client.get("/api/v1/shorts", headers=headers)).json()["shorts"]}
        gallery = {row["id"]: row for row in (await client.get("/api/v1/characters/1/gallery", headers=headers)).json()["items"]}
        return shorts, gallery

    for label, headers in (("게스트", WEB), ("미인증 회원", _auth(1) | WEB), ("인증 미성년", _auth(2) | WEB)):
        shorts, gallery = await fetch(headers)
        assert shorts[12]["video_url"] is None, f"{label}에게 성인 숏츠 원본이 나갔다"
        assert shorts[12]["variants"] == {}
        assert gallery[12]["media_urls"] == [], f"{label}에게 성인 게시글 원본이 나갔다"
        # 미리보기는 **흐린 사본**만 준다. 원본 썸네일을 주면 화면의 흐림을 걷어 내고 원본을 볼
        # 수 있었다 — 주소만 알면 인증 없이 열렸다.
        assert gallery[12]["thumb_urls"] and all("thumb_blur" in u for u in gallery[12]["thumb_urls"]), (
            f"{label}에게 성인 게시글의 원본 썸네일이 나갔다"
        )
        assert shorts[12]["thumbnail_url"] and "thumb_blur" in shorts[12]["thumbnail_url"], (
            f"{label}에게 성인 숏츠의 원본 썸네일이 나갔다"
        )
        # 전체 이용가 편은 그대로다.
        assert shorts[11]["video_url"] and gallery[11]["media_urls"]

    shorts, gallery = await fetch(_auth(3) | WEB)
    assert shorts[12]["video_url"], "인증 성인에게 성인 숏츠가 안 열렸다"
    assert "original_thumb" in shorts[12]["thumbnail_url"], "인증 성인에게 흐린 썸네일이 나갔다"
    assert all("original_thumb" in u for u in gallery[12]["thumb_urls"])
    assert gallery[12]["media_urls"], "인증 성인에게 성인 게시글이 안 열렸다"
