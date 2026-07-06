from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.models.gallery.gallery import Gallery
from app.models.member.member import Member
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

    async def test_gallery_count_zero_with_no_galleries(self, db):
        await _make_character(db, 1)

        result = await get_character_profile(db, character_id=1)

        assert result.gallery_count == 0

    async def test_gallery_count_matches_actual_galleries(self, db):
        await _make_character(db, 1)
        await _make_gallery(db, 10, character_id=1)
        await _make_gallery(db, 20, character_id=1)

        result = await get_character_profile(db, character_id=1)

        assert result.gallery_count == 2

    async def test_gallery_count_only_counts_own_character(self, db):
        await _make_character(db, 1)
        await _make_character(db, 2)
        await _make_gallery(db, 10, character_id=1)
        await _make_gallery(db, 20, character_id=2)

        result = await get_character_profile(db, character_id=1)

        assert result.gallery_count == 1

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

    async def test_is_following_false_not_affected_by_other_member_follow(self, db):
        await _make_character(db, 1)
        await _make_member(db, 99)
        await _make_member(db, 100)
        await _make_follow(db, follow_id=1, member_id=100, character_id=1)

        result = await get_character_profile(db, character_id=1, member_id=99)

        assert result.is_following is False
