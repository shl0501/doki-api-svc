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


async def test_character_profile_fields(db):
    c = Character(
        id=1,
        voice_id=999,
        name="Vivian",
        gender="여성",
        age="17",
        description="Aditum의 Audacia 소속 학생",
        job="학생",
        height="165cm",
        hobby="독서",
        likes="딸기우유",
        tmi="사실 왼손잡이야",
    )
    db.add(c)
    await db.flush()
    assert c.gender == "여성"
    assert c.age == "17"
    assert c.height == "165cm"
    assert c.tmi == "사실 왼손잡이야"


async def test_gallery_caption_and_created_at(db):
    db.add(Character(id=1, voice_id=999))
    g = Gallery(id=1, character_id=1, caption="오늘의 나 🌙")
    db.add(g)
    await db.flush()
    assert g.caption == "오늘의 나 🌙"
    assert g.created_at is not None
