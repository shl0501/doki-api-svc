from datetime import datetime, timezone

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.models.member.member import Member
from app.models.post.post import Post
from app.services.character import get_character_profile


async def _make_character(db, character_id: int, name: str = "TestChar", handle: str | None = None):
    c = Character(id=character_id, voice_id=999, name=name, handle=handle)
    db.add(c)
    await db.flush()
    return c


async def _make_member(db, member_id: int):
    m = Member(id=member_id, status="active")
    db.add(m)
    await db.flush()
    return m


async def _make_post(db, post_id: int, character_id: int, visibility: str = "public"):
    p = Post(
        id=post_id,
        character_id=character_id,
        content="test",
        visibility=visibility,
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


class TestGetCharacterProfile:
    async def test_returns_none_for_missing_character(self, db):
        result = await get_character_profile(db, character_id=999)

        assert result is None

    async def test_returns_character_fields(self, db):
        await _make_character(db, 1, name="Vivian", handle="vivian_ai")

        result = await get_character_profile(db, character_id=1)

        assert result is not None
        assert result.character.name == "Vivian"
        assert result.character.handle == "vivian_ai"

    async def test_post_count_zero_with_no_posts(self, db):
        await _make_character(db, 1)

        result = await get_character_profile(db, character_id=1)

        assert result.post_count == 0

    async def test_post_count_matches_actual_posts(self, db):
        await _make_character(db, 1)
        await _make_post(db, 10, character_id=1)
        await _make_post(db, 20, character_id=1)

        result = await get_character_profile(db, character_id=1)

        assert result.post_count == 2

    async def test_post_count_only_counts_own_character_posts(self, db):
        await _make_character(db, 1)
        await _make_character(db, 2)
        await _make_post(db, 10, character_id=1)
        await _make_post(db, 20, character_id=2)

        result = await get_character_profile(db, character_id=1)

        assert result.post_count == 1

    async def test_is_following_none_without_member_id(self, db):
        await _make_character(db, 1)

        result = await get_character_profile(db, character_id=1, member_id=None)

        assert result.is_following is None

    async def test_is_following_false_when_not_following(self, db):
        await _make_character(db, 1)
        await _make_member(db, 99)

        result = await get_character_profile(db, character_id=1, member_id=99)

        assert result.is_following is False

    async def test_is_following_true_when_following(self, db):
        await _make_character(db, 1)
        await _make_member(db, 99)
        await _make_follow(db, follow_id=1, member_id=99, character_id=1)

        result = await get_character_profile(db, character_id=1, member_id=99)

        assert result.is_following is True

    async def test_post_count_excludes_non_public_posts(self, db):
        await _make_character(db, 1)
        await _make_post(db, 10, character_id=1, visibility="public")
        await _make_post(db, 20, character_id=1, visibility="private")

        result = await get_character_profile(db, character_id=1)

        assert result.post_count == 1

    async def test_is_following_false_not_affected_by_other_member_follow(self, db):
        await _make_character(db, 1)
        await _make_member(db, 99)
        await _make_member(db, 100)
        await _make_follow(db, follow_id=1, member_id=100, character_id=1)

        result = await get_character_profile(db, character_id=1, member_id=99)

        assert result.is_following is False
