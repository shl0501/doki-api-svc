import pytest
from sqlalchemy.exc import IntegrityError

from app.models.character.character import Character
from app.models.media.media import Media
from app.models.member.member import Member
from app.models.shorts.shorts import Shorts
from app.models.shorts.shorts_like import ShortsLike


async def _fixtures(db):
    db.add(Character(id=1, voice_id=999, name="Vivian"))
    db.add(Media(id=5, media_type="video"))
    db.add(Member(id=9, status="active"))
    await db.flush()


async def test_shorts_insert_defaults(db):
    await _fixtures(db)
    s = Shorts(id=1, character_id=1, media_id=5, caption="오늘 밤 🌙", sound="Midnight Mood")
    db.add(s)
    await db.flush()

    assert s.like_count == 0
    assert s.comment_count == 0
    assert s.created_at is not None


async def test_shorts_like_unique_per_member(db):
    await _fixtures(db)
    db.add(Shorts(id=1, character_id=1, media_id=5))
    await db.flush()

    db.add(ShortsLike(id=1, member_id=9, shorts_id=1))
    await db.flush()

    db.add(ShortsLike(id=2, member_id=9, shorts_id=1))
    with pytest.raises(IntegrityError):
        await db.flush()
