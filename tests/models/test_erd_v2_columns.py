from datetime import datetime, timedelta, timezone

from app.models.character.character import Character
from app.models.gallery.gallery import Gallery
from app.models.member.auth_session import AuthSession
from app.models.member.member import Member


async def test_auth_session_insert(db):
    db.add(Member(id=1, status="guest"))
    await db.flush()

    s = AuthSession(
        id=1,
        member_id=1,
        refresh_token_hash="a" * 64,
        expires_at=datetime.now(timezone.utc) + timedelta(days=14),
    )
    db.add(s)
    await db.flush()
    assert s.created_at is not None


async def test_character_is_online_defaults_false(db):
    c = Character(id=1, voice_id=999, name="Vivian")
    db.add(c)
    await db.flush()
    assert c.is_online is False


async def test_gallery_caption_and_created_at(db):
    db.add(Character(id=1, voice_id=999))
    g = Gallery(id=1, character_id=1, caption="오늘의 나 🌙")
    db.add(g)
    await db.flush()
    assert g.caption == "오늘의 나 🌙"
    assert g.created_at is not None
