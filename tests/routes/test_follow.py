from app.models.character.character import Character
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.member.member import Member
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=10, name="Vivian"))
    await db.flush()


async def test_follow_then_unfollow(client, db):
    await _seed(db)

    r = await client.post("/api/v1/characters/10/follow", headers=_auth(1))
    assert r.status_code == 200
    assert r.json() == {"character_id": 10, "following": True}

    # 멱등: 재요청해도 중복 생성 없음
    r2 = await client.post("/api/v1/characters/10/follow", headers=_auth(1))
    assert r2.json() == {"character_id": 10, "following": True}

    r3 = await client.delete("/api/v1/characters/10/follow", headers=_auth(1))
    assert r3.json() == {"character_id": 10, "following": False}


async def test_follow_requires_auth(client, db):
    await _seed(db)
    r = await client.post("/api/v1/characters/10/follow")
    assert r.status_code == 401


async def test_follow_missing_character_404(client, db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.post("/api/v1/characters/999/follow", headers=_auth(1))
    assert r.status_code == 404


async def test_unfollow_missing_character_404(client, db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.delete("/api/v1/characters/999/follow", headers=_auth(1))
    assert r.status_code == 404


async def test_following_list(client, db):
    await _seed(db)
    await client.post("/api/v1/characters/10/follow", headers=_auth(1))
    r = await client.get("/api/v1/members/me/following", headers=_auth(1))
    assert r.status_code == 200
    assert [c["id"] for c in r.json()["characters"]] == [10]


async def test_following_uses_account_language(client, db):
    await _seed(db)
    member = await db.get(Member, 1)
    member.preferred_locale = "hi-IN"
    db.add(CharacterProfileCard(character_id=10, locale="hi", name="विवियन"))
    await db.flush()
    await client.post("/api/v1/characters/10/follow", headers=_auth(1))

    response = await client.get("/api/v1/members/me/following", headers=_auth(1))
    assert response.json()["characters"][0]["name"] == "विवियन"
    korean = await client.get("/api/v1/members/me/following?locale=ko", headers=_auth(1))
    assert korean.json()["characters"][0]["name"] == "Vivian"


async def test_unfollow_when_not_following_is_idempotent(client, db):
    await _seed(db)
    # 팔로우한 적 없어도 언팔로우는 200(멱등)
    r = await client.delete("/api/v1/characters/10/follow", headers=_auth(1))
    assert r.status_code == 200
    assert r.json() == {"character_id": 10, "following": False}
