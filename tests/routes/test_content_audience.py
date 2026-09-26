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


async def test_character_list_hides_adult_until_verified_adult_on_web(client, db):
    await _seed_viewers(db)

    anonymous = await client.get("/api/v1/characters", headers=WEB)
    unverified = await client.get("/api/v1/characters", headers=_auth(1) | WEB)
    minor = await client.get("/api/v1/characters", headers=_auth(2) | WEB)
    adult = await client.get("/api/v1/characters", headers=_auth(3) | WEB)

    assert [row["id"] for row in anonymous.json()["characters"]] == [1]
    assert [row["id"] for row in unverified.json()["characters"]] == [1]
    assert [row["id"] for row in minor.json()["characters"]] == [1]
    assert [row["id"] for row in adult.json()["characters"]] == [1, 2]
    assert adult.json()["characters"][1]["audience_rating"] == "ADULT"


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


async def test_item_rating_hides_individual_posts_from_non_adult_viewers(client, db):
    """전체 이용가 캐릭터의 성인용 몇 편(항목 단위)이 목록에서 빠진다."""
    await _seed_viewers(db)
    await _seed_rated_items(db)

    app_shorts = await client.get("/api/v1/shorts", headers=_auth(3))
    web_shorts = await client.get("/api/v1/shorts", headers=_auth(3) | WEB)
    app_gallery = await client.get("/api/v1/characters/1/gallery", headers=_auth(3))
    web_gallery = await client.get(
        "/api/v1/characters/1/gallery", headers=_auth(3) | WEB
    )

    assert [row["id"] for row in app_shorts.json()["shorts"]] == [11]
    assert sorted(row["id"] for row in web_shorts.json()["shorts"]) == [11, 12]
    assert [row["id"] for row in app_gallery.json()["items"]] == [11]
    assert sorted(row["id"] for row in web_gallery.json()["items"]) == [11, 12]
