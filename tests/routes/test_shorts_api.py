from app.models.character.character import Character
from app.models.media.media import Media
from app.models.member.member import Member
from app.models.shorts.shorts import Shorts
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, is_active=True, voice_id=9, name="Vivian", handle="vivian_ai"))
    db.add(Media(id=1, media_type="video"))
    db.add(Shorts(id=100, character_id=1, media_id=1, caption="오늘 밤", sound="Midnight", like_count=3))
    await db.flush()


async def _seed_more_characters(db):
    # character_id 필터 검증용: 활성 캐릭터 하나 더 + 비활성 캐릭터 하나
    db.add(Character(id=2, is_active=True, voice_id=9, name="Luna", handle="luna_ai"))
    db.add(Media(id=2, media_type="video"))
    db.add(Shorts(id=200, character_id=2, media_id=2, caption="새벽", sound="Dawn"))
    db.add(Character(id=3, is_active=False, voice_id=9, name="Ghost", handle="ghost_ai"))
    db.add(Media(id=3, media_type="video"))
    db.add(Shorts(id=300, character_id=3, media_id=3, caption="숨김", sound="Hidden"))
    await db.flush()


async def test_list_shorts_anonymous(client, db):
    await _seed(db)
    r = await client.get("/api/v1/shorts?limit=10")
    assert r.status_code == 200
    item = r.json()["shorts"][0]
    assert item["id"] == 100
    assert item["character_name"] == "Vivian"
    assert item["like_count"] == 3
    assert item["liked"] is False


async def test_list_shorts_with_stale_token_degrades_to_anonymous(client, db):
    # 만료·손상 토큰이어도 공개 목록은 401이 아니라 익명(liked=false)으로 열람 가능해야 한다
    await _seed(db)
    r = await client.get("/api/v1/shorts", headers={"Authorization": "Bearer garbage.token.value"})
    assert r.status_code == 200
    assert r.json()["shorts"][0]["liked"] is False


async def test_list_shorts_filtered_by_character(client, db):
    # 프로필 영상 탭이 쓰는 필터 — 그 캐릭터의 쇼츠만 온다
    await _seed(db)
    await _seed_more_characters(db)
    r = await client.get("/api/v1/shorts?character_id=1")
    assert r.status_code == 200
    assert [s["id"] for s in r.json()["shorts"]] == [100]


async def test_list_shorts_filter_unknown_character_returns_empty(client, db):
    # 없는 캐릭터는 404가 아니라 빈 목록 — 목록 API의 "없음"은 항상 빈 배열이다
    await _seed(db)
    r = await client.get("/api/v1/shorts?character_id=999")
    assert r.status_code == 200
    assert r.json()["shorts"] == []


async def test_list_shorts_filter_keeps_inactive_hidden(client, db):
    # character_id를 직접 지정해도 비활성 캐릭터 숨김은 뚫리지 않는다
    await _seed(db)
    await _seed_more_characters(db)
    r = await client.get("/api/v1/shorts?character_id=3")
    assert r.status_code == 200
    assert r.json()["shorts"] == []


async def test_like_then_unlike(client, db):
    await _seed(db)
    r = await client.post("/api/v1/shorts/100/like", headers=_auth(1))
    assert r.json() == {"liked": True, "like_count": 4}

    # 목록의 liked 반영
    listed = (await client.get("/api/v1/shorts", headers=_auth(1))).json()["shorts"][0]
    assert listed["liked"] is True

    r2 = await client.delete("/api/v1/shorts/100/like", headers=_auth(1))
    assert r2.json() == {"liked": False, "like_count": 3}


async def test_like_requires_auth(client, db):
    await _seed(db)
    r = await client.post("/api/v1/shorts/100/like")
    assert r.status_code == 401


async def test_like_missing_shorts_404(client, db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.post("/api/v1/shorts/999/like", headers=_auth(1))
    assert r.status_code == 404
