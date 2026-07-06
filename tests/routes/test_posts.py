import pytest
from datetime import datetime, timezone

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.models.member.member import Member
from app.models.post.post import Post
from app.models.post.post_like import PostLike
from app.services.auth import create_access_token


async def make_character(db, character_id: int, name: str = "TestChar"):
    c = Character(id=character_id, voice_id=999, name=name)
    db.add(c)
    await db.flush()
    return c


async def make_member(db, member_id: int):
    m = Member(id=member_id, status="active")
    db.add(m)
    await db.flush()
    return m


async def make_post(db, post_id: int, character_id: int, visibility: str = "public"):
    p = Post(
        id=post_id,
        character_id=character_id,
        content="hello",
        visibility=visibility,
        likes=5,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(p)
    await db.flush()
    return p


_like_id = 0


async def make_like(db, member_id: int, post_id: int):
    global _like_id
    _like_id += 1
    like = PostLike(id=_like_id, member_id=member_id, post_id=post_id)
    db.add(like)
    await db.flush()


_follow_id = 0


async def make_follow(db, member_id: int, character_id: int):
    global _follow_id
    _follow_id += 1
    f = CharacterFollow(id=_follow_id, member_id=member_id, character_id=character_id)
    db.add(f)
    await db.flush()


def auth_headers(member_id: int) -> dict:
    token = create_access_token(member_id)
    return {"Authorization": f"Bearer {token}"}


class TestListFeed:
    async def test_returns_200_without_auth(self, client, db):
        await make_character(db, 1)
        await make_post(db, 10, character_id=1)

        response = await client.get("/api/v1/posts")

        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["id"] == 10

    async def test_liked_false_without_auth(self, client, db):
        await make_character(db, 1)
        await make_member(db, 1)
        await make_post(db, 10, character_id=1)
        await make_like(db, member_id=1, post_id=10)

        response = await client.get("/api/v1/posts")

        assert response.json()["items"][0]["liked"] is False

    async def test_liked_true_with_auth(self, client, db):
        await make_character(db, 1)
        await make_member(db, 99)
        await make_post(db, 10, character_id=1)
        await make_like(db, member_id=99, post_id=10)

        response = await client.get("/api/v1/posts", headers=auth_headers(99))

        assert response.json()["items"][0]["liked"] is True

    async def test_private_posts_excluded(self, client, db):
        await make_character(db, 1)
        await make_post(db, 10, character_id=1, visibility="private")

        response = await client.get("/api/v1/posts")

        assert response.json()["items"] == []

    async def test_follow_filter_requires_auth(self, client, db):
        response = await client.get("/api/v1/posts?filter=follow")

        assert response.status_code == 401

    async def test_follow_filter_with_auth(self, client, db):
        await make_character(db, 1)
        await make_character(db, 2)
        await make_member(db, 99)
        await make_post(db, 10, character_id=1)
        await make_post(db, 20, character_id=2)
        await make_follow(db, member_id=99, character_id=1)

        response = await client.get(
            "/api/v1/posts?filter=follow", headers=auth_headers(99)
        )

        data = response.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["id"] == 10

    async def test_next_cursor_present_when_more_pages(self, client, db):
        await make_character(db, 1)
        for i in range(1, 4):
            await make_post(db, i * 10, character_id=1)

        response = await client.get("/api/v1/posts?limit=2")

        data = response.json()
        assert len(data["items"]) == 2
        assert data["next_cursor"] is not None

    async def test_next_cursor_null_on_last_page(self, client, db):
        await make_character(db, 1)
        await make_post(db, 10, character_id=1)

        response = await client.get("/api/v1/posts?limit=20")

        assert response.json()["next_cursor"] is None

    async def test_invalid_cursor_returns_400(self, client, db):
        response = await client.get("/api/v1/posts?cursor=notvalidbase64!!!")

        assert response.status_code == 400

    async def test_limit_above_50_returns_422(self, client, db):
        response = await client.get("/api/v1/posts?limit=51")

        assert response.status_code == 422


class TestListCharacterPosts:
    async def test_returns_posts_for_character(self, client, db):
        await make_character(db, 1, name="Vivian")
        await make_character(db, 2, name="Iris")
        await make_post(db, 10, character_id=1)
        await make_post(db, 20, character_id=2)

        response = await client.get("/api/v1/characters/1/posts")

        data = response.json()
        assert response.status_code == 200
        assert len(data["items"]) == 1
        assert data["items"][0]["id"] == 10
        assert data["items"][0]["character_name"] == "Vivian"

    async def test_nonexistent_character_returns_404(self, client, db):
        response = await client.get("/api/v1/characters/999/posts")

        assert response.status_code == 404

    async def test_liked_with_auth(self, client, db):
        await make_character(db, 1)
        await make_member(db, 99)
        await make_post(db, 10, character_id=1)
        await make_like(db, member_id=99, post_id=10)

        response = await client.get(
            "/api/v1/characters/1/posts", headers=auth_headers(99)
        )

        assert response.json()["items"][0]["liked"] is True
