from datetime import datetime, timezone

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.models.member.member import Member
from app.models.post.post import Post
from app.services.auth import create_access_token


async def _make_character(
    db,
    character_id: int,
    name: str = "TestChar",
    handle: str | None = None,
    total_follower: int = 0,
):
    c = Character(
        id=character_id,
        voice_id=999,
        name=name,
        handle=handle,
        total_follower=total_follower,
    )
    db.add(c)
    await db.flush()
    return c


async def _make_member(db, member_id: int):
    m = Member(id=member_id, status="active")
    db.add(m)
    await db.flush()
    return m


async def _make_post(db, post_id: int, character_id: int):
    p = Post(
        id=post_id,
        character_id=character_id,
        content="test",
        visibility="public",
        likes=0,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(p)
    await db.flush()
    return p


async def _make_follow(db, follow_id: int, member_id: int, character_id: int):
    f = CharacterFollow(id=follow_id, member_id=member_id, character_id=character_id)
    db.add(f)
    await db.flush()
    return f


def _auth_headers(member_id: int) -> dict:
    token = create_access_token(member_id)
    return {"Authorization": f"Bearer {token}"}


class TestGetCharacterProfile:
    async def test_returns_profile_without_auth(self, client, db):
        await _make_character(db, 1, name="Vivian", handle="vivian_ai", total_follower=18000)
        await _make_post(db, 10, character_id=1)
        await _make_post(db, 20, character_id=1)

        response = await client.get("/api/v1/characters/1")

        assert response.status_code == 200
        data = response.json()
        assert data["id"] == 1
        assert data["name"] == "Vivian"
        assert data["handle"] == "vivian_ai"
        assert data["total_follower"] == 18000
        assert data["post_count"] == 2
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
