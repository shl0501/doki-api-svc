import pytest
from datetime import datetime, timezone

from app.models.member.member import Member
from app.models.post.post import Post
from app.models.post.post_like import PostLike
from app.services.post import get_liked_set


async def _make_member(db, member_id: int):
    m = Member(id=member_id, status="active")
    db.add(m)
    await db.flush()
    return m


async def _make_post(db, post_id: int, character_id: int = 1, visibility: str = "public"):
    p = Post(
        id=post_id,
        character_id=character_id,
        content="test content",
        visibility=visibility,
        likes=0,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    db.add(p)
    await db.flush()
    return p


_like_id_counter = 0


async def _make_like(db, member_id: int, post_id: int):
    global _like_id_counter
    _like_id_counter += 1
    like = PostLike(id=_like_id_counter, member_id=member_id, post_id=post_id)
    db.add(like)
    await db.flush()
    return like


class TestGetLikedSet:
    async def test_returns_liked_post_ids(self, db):
        await _make_member(db, 1)
        await _make_post(db, 10)
        await _make_post(db, 11)
        await _make_like(db, member_id=1, post_id=10)

        result = await get_liked_set(db, member_id=1, post_ids=[10, 11])

        assert result == {10}

    async def test_empty_post_ids_returns_empty_set(self, db):
        await _make_member(db, 1)

        result = await get_liked_set(db, member_id=1, post_ids=[])

        assert result == set()

    async def test_no_likes_returns_empty_set(self, db):
        await _make_member(db, 1)
        await _make_post(db, 10)

        result = await get_liked_set(db, member_id=1, post_ids=[10])

        assert result == set()

    async def test_only_returns_current_member_likes(self, db):
        await _make_member(db, 1)
        await _make_member(db, 2)
        await _make_post(db, 10)
        await _make_like(db, member_id=2, post_id=10)

        result = await get_liked_set(db, member_id=1, post_ids=[10])

        assert result == set()


from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.services.post import get_posts


async def _make_character(db, character_id: int, name: str = None):
    c = Character(id=character_id, voice_id=999, name=name or f"Char{character_id}")
    db.add(c)
    await db.flush()
    return c


_follow_id_counter = 0


async def _make_follow(db, member_id: int, character_id: int):
    global _follow_id_counter
    _follow_id_counter += 1
    f = CharacterFollow(id=_follow_id_counter, member_id=member_id, character_id=character_id)
    db.add(f)
    await db.flush()
    return f


class TestGetPosts:
    async def test_returns_public_posts_only(self, db):
        await _make_character(db, 1)
        await _make_post(db, 10, character_id=1, visibility="public")
        await _make_post(db, 11, character_id=1, visibility="private")

        posts, next_cursor = await get_posts(db, limit=20)

        assert len(posts) == 1
        assert posts[0].id == 10
        assert next_cursor is None

    async def test_returns_newest_first(self, db):
        await _make_character(db, 1)
        await _make_post(db, 10, character_id=1)
        await _make_post(db, 20, character_id=1)
        await _make_post(db, 30, character_id=1)

        posts, _ = await get_posts(db, limit=20)

        assert [p.id for p in posts] == [30, 20, 10]

    async def test_cursor_paginates(self, db):
        await _make_character(db, 1)
        for i in range(1, 6):
            await _make_post(db, i * 10, character_id=1)

        posts_page1, cursor = await get_posts(db, limit=2)
        assert [p.id for p in posts_page1] == [50, 40]
        assert cursor is not None

        from app.services.post import decode_cursor
        payload = decode_cursor(cursor)
        posts_page2, cursor2 = await get_posts(db, cursor_payload=payload, limit=2)
        assert [p.id for p in posts_page2] == [30, 20]

    async def test_no_next_cursor_on_last_page(self, db):
        await _make_character(db, 1)
        await _make_post(db, 10, character_id=1)

        _, next_cursor = await get_posts(db, limit=20)

        assert next_cursor is None

    async def test_filter_by_character_id(self, db):
        await _make_character(db, 1)
        await _make_character(db, 2)
        await _make_post(db, 10, character_id=1)
        await _make_post(db, 20, character_id=2)

        posts, _ = await get_posts(db, character_id=1, limit=20)

        assert len(posts) == 1
        assert posts[0].id == 10

    async def test_filter_by_follow(self, db):
        await _make_member(db, 1)
        await _make_character(db, 1)
        await _make_character(db, 2)
        await _make_post(db, 10, character_id=1)
        await _make_post(db, 20, character_id=2)
        await _make_follow(db, member_id=1, character_id=1)

        posts, _ = await get_posts(db, follow_member_id=1, limit=20)

        assert len(posts) == 1
        assert posts[0].id == 10
