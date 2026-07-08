from app.models.character.character import Character
from app.models.member.member import Member
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=10, voice_id=9, name="Vivian", total_follower=5))
    await db.flush()


async def test_follow_then_unfollow(client, db):
    await _seed(db)

    r = await client.post("/api/v1/characters/10/follow", headers=_auth(1))
    assert r.status_code == 200
    assert r.json() == {"character_id": 10, "following": True, "follower_count": 6}

    # 멱등: 재요청해도 중복 생성 없음
    r2 = await client.post("/api/v1/characters/10/follow", headers=_auth(1))
    assert r2.json()["follower_count"] == 6

    r3 = await client.delete("/api/v1/characters/10/follow", headers=_auth(1))
    assert r3.json() == {"character_id": 10, "following": False, "follower_count": 5}


async def test_follow_requires_auth(client, db):
    await _seed(db)
    r = await client.post("/api/v1/characters/10/follow")
    assert r.status_code == 401


async def test_follow_missing_character_404(client, db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.post("/api/v1/characters/999/follow", headers=_auth(1))
    assert r.status_code == 404


async def test_following_list(client, db):
    await _seed(db)
    await client.post("/api/v1/characters/10/follow", headers=_auth(1))
    r = await client.get("/api/v1/members/me/following", headers=_auth(1))
    assert r.status_code == 200
    assert [c["id"] for c in r.json()["characters"]] == [10]


async def test_unfollow_null_counter_returns_zero(client, db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=10, voice_id=9, name="V"))  # total_follower = NULL
    await db.flush()
    r = await client.delete("/api/v1/characters/10/follow", headers=_auth(1))
    assert r.status_code == 200
    assert r.json()["follower_count"] == 0


async def test_follow_null_counter_starts_at_one(client, db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=10, voice_id=9, name="V"))  # total_follower = NULL
    await db.flush()
    r = await client.post("/api/v1/characters/10/follow", headers=_auth(1))
    assert r.status_code == 200
    assert r.json()["follower_count"] == 1
