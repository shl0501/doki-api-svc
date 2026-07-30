from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.models.character.character_media import CharacterMedia
from app.models.gallery.gallery import Gallery
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.member.member import Member
from app.services.auth import create_access_token


async def _make_character(
    db,
    character_id: int,
    name: str = "TestChar",
    handle: str | None = None,
    description: str | None = None,
):
    c = Character(
        id=character_id,
        voice_id=999,
        name=name,
        handle=handle,
        description=description,
    )
    db.add(c)
    await db.flush()
    return c


async def _make_member(db, member_id: int):
    m = Member(id=member_id, status="active")
    db.add(m)
    await db.flush()
    return m


async def _make_gallery(db, gallery_id: int, character_id: int):
    g = Gallery(id=gallery_id, character_id=character_id)
    db.add(g)
    await db.flush()
    return g


async def _make_follow(db, follow_id: int, member_id: int, character_id: int):
    f = CharacterFollow(id=follow_id, member_id=member_id, character_id=character_id)
    db.add(f)
    await db.flush()
    return f


async def _add_profile_media(
    db, character_id: int, usage_type: str, key: str, *, media_type="video", order=0
):
    m = Media(media_type=media_type, status="ready")
    db.add(m)
    await db.flush()
    db.add(FileStore(media_id=m.id, variant_type="original", key=key, size_byte=1))
    db.add(
        CharacterMedia(
            character_id=character_id,
            media_id=m.id,
            usage_type=usage_type,
            content_order=order,
        )
    )
    await db.flush()
    return m


def _auth_headers(member_id: int) -> dict:
    token = create_access_token(member_id)
    return {"Authorization": f"Bearer {token}"}


class TestGetCharacterProfile:
    async def test_returns_profile_without_auth(self, client, db):
        await _make_character(
            db, 1, name="Vivian", handle="vivian_ai", description="소개글"
        )
        await _make_gallery(db, 10, character_id=1)
        await _make_gallery(db, 20, character_id=1)

        response = await client.get("/api/v1/characters/1")

        assert response.status_code == 200
        data = response.json()
        assert data["id"] == 1
        assert data["name"] == "Vivian"
        assert data["handle"] == "vivian_ai"
        assert data["description"] == "소개글"
        assert data["gallery_count"] == 2
        assert data["is_following"] is None

    async def test_returns_404_for_missing_character(self, client, db):
        response = await client.get("/api/v1/characters/999")

        assert response.status_code == 404

    async def test_is_following_false_with_auth_not_following(self, client, db):
        await _make_character(db, 1)
        await _make_member(db, 99)

        response = await client.get("/api/v1/characters/1", headers=_auth_headers(99))

        assert response.status_code == 200
        assert response.json()["is_following"] is False

    async def test_is_following_true_with_auth_following(self, client, db):
        await _make_character(db, 1)
        await _make_member(db, 99)
        await _make_follow(db, follow_id=1, member_id=99, character_id=1)

        response = await client.get("/api/v1/characters/1", headers=_auth_headers(99))

        assert response.status_code == 200
        assert response.json()["is_following"] is True

    async def test_handle_null_when_not_set(self, client, db):
        await _make_character(db, 1, handle=None)

        response = await client.get("/api/v1/characters/1")

        assert response.status_code == 200
        assert response.json()["handle"] is None


class TestProfileMediaUrls:
    async def test_returns_photo_and_video_urls(self, client, db):
        await _make_character(db, 1)
        await _add_profile_media(
            db, 1, "profile_photo", "characters/1/profile/pic/original.png", media_type="image"
        )
        await _add_profile_media(db, 1, "explore_video", "characters/1/profile/vid/original.mp4")

        data = (await client.get("/api/v1/characters/1")).json()

        assert "characters/1/profile/pic/original.png" in data["profile_photo_url"]
        assert "characters/1/profile/vid/original.mp4" in data["profile_video_url"]

    async def test_urls_are_null_without_media(self, client, db):
        await _make_character(db, 1)

        data = (await client.get("/api/v1/characters/1")).json()

        assert data["profile_photo_url"] is None
        assert data["profile_video_url"] is None

    async def test_photo_only_leaves_video_null(self, client, db):
        await _make_character(db, 1)
        await _add_profile_media(
            db, 1, "profile_photo", "characters/1/profile/pic/original.png", media_type="image"
        )

        data = (await client.get("/api/v1/characters/1")).json()

        assert data["profile_photo_url"] is not None
        assert data["profile_video_url"] is None

    async def test_uses_first_by_content_order(self, client, db):
        """같은 usage_type이 여러 개면 content_order가 앞선 것을 쓴다(탐색 피드와 동일 규칙)."""
        await _make_character(db, 1)
        await _add_profile_media(
            db, 1, "profile_photo", "characters/1/profile/second/original.png",
            media_type="image", order=1,
        )
        await _add_profile_media(
            db, 1, "profile_photo", "characters/1/profile/first/original.png",
            media_type="image", order=0,
        )

        data = (await client.get("/api/v1/characters/1")).json()

        assert "first" in data["profile_photo_url"]
