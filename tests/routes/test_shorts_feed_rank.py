"""앱 전체 쇼츠 피드: 안 본 편 먼저, 본 편은 맨 아래(`shorts.feed_unseen_first`)."""

from app.models.character.character import Character
from app.models.media.media import Media
from app.models.member.member import Member
from app.models.shorts.shorts import Shorts
from app.services.auth import create_access_token
from tests.app_settings_seed import set_app_setting


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db):
    """캐릭터 1 이 최근에 세 편을 몰아 올렸다(105·104·103). 캐릭터 2 는 그 전에 두 편."""
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, is_active=True, name="A", handle="a"))
    db.add(Character(id=2, is_active=True, name="B", handle="b"))
    for sid, cid in ((101, 2), (102, 2), (103, 1), (104, 1), (105, 1)):
        db.add(Media(id=sid, media_type="video"))
        db.add(Shorts(id=sid, character_id=cid, media_id=sid, caption=str(sid)))
    await db.flush()


async def _ids(client, *, headers=None, url="/api/v1/shorts?limit=20"):
    r = await client.get(url, headers=headers or {})
    assert r.status_code == 200, r.text
    return [s["id"] for s in r.json()["shorts"]]


async def test_switch_off_keeps_newest_first(client, db):
    await _seed(db)
    assert await _ids(client, headers=_auth(1)) == [105, 104, 103, 102, 101]


async def test_unseen_first_spreads_characters_and_sinks_seen(client, db):
    await _seed(db)
    await set_app_setting(db, "shorts.feed_unseen_first", "true")

    # 아무것도 안 봤으면: 최신순이되 같은 캐릭터가 연달아 오지 않는다.
    assert await _ids(client, headers=_auth(1)) == [105, 102, 104, 101, 103]

    for sid in (105, 101):
        r = await client.post(f"/api/v1/shorts/{sid}/view", headers=_auth(1))
        assert r.status_code == 204
    # 본 편은 맨 아래, 먼저 본 편(105)이 앞이다.
    assert await _ids(client, headers=_auth(1)) == [104, 102, 103, 105, 101]


async def test_pinned_stays_on_top_even_when_seen(client, db):
    await _seed(db)
    await set_app_setting(db, "shorts.feed_unseen_first", "true")
    pinned = await db.get(Shorts, 101)
    pinned.sort_order = 5
    await db.flush()
    await client.post("/api/v1/shorts/101/view", headers=_auth(1))

    assert (await _ids(client, headers=_auth(1)))[0] == 101


async def test_pages_do_not_repeat_when_viewing_mid_scroll(client, db):
    await _seed(db)
    await set_app_setting(db, "shorts.feed_unseen_first", "true")

    first = (await client.get("/api/v1/shorts?limit=2", headers=_auth(1))).json()
    seen_ids = [s["id"] for s in first["shorts"]]
    # 첫 장을 보고 난 뒤 다음 장을 받는다 — 방금 본 편이 순서를 흔들면 안 된다.
    for sid in seen_ids:
        await client.post(f"/api/v1/shorts/{sid}/view", headers=_auth(1))
    cursor = first["next_cursor"]
    while cursor:
        page = (await client.get(f"/api/v1/shorts?limit=2&cursor={cursor}", headers=_auth(1))).json()
        seen_ids += [s["id"] for s in page["shorts"]]
        cursor = page["next_cursor"]
    assert sorted(seen_ids) == [101, 102, 103, 104, 105]
    assert len(seen_ids) == len(set(seen_ids))


async def test_character_list_and_web_keep_their_order(client, db):
    await _seed(db)
    await set_app_setting(db, "shorts.feed_unseen_first", "true")
    await client.post("/api/v1/shorts/105/view", headers=_auth(1))

    assert await _ids(client, headers=_auth(1), url="/api/v1/shorts?character_id=1") == [105, 104, 103]


async def test_anonymous_gets_spread_order(client, db):
    await _seed(db)
    await set_app_setting(db, "shorts.feed_unseen_first", "true")
    assert await _ids(client) == [105, 102, 104, 101, 103]


async def test_view_requires_login_and_existing_shorts(client, db):
    await _seed(db)
    assert (await client.post("/api/v1/shorts/105/view")).status_code == 401
    assert (await client.post("/api/v1/shorts/999/view", headers=_auth(1))).status_code == 404
    # 두 번 보내도 된다.
    for _ in range(2):
        assert (await client.post("/api/v1/shorts/105/view", headers=_auth(1))).status_code == 204


async def test_missing_switch_row_falls_back_to_newest_first(client, db):
    from tests.app_settings_seed import delete_app_setting

    await _seed(db)
    await delete_app_setting(db, "shorts.feed_unseen_first")
    assert await _ids(client, headers=_auth(1)) == [105, 104, 103, 102, 101]


async def _categories(db):
    from app.models.character.character_category import CharacterCategory, CharacterCategoryMember

    db.add(CharacterCategory(id=1, key="female", labels={"ko": "여자"}, sort_order=1, is_active=True))
    await db.flush()
    db.add(CharacterCategoryMember(category_id=1, character_id=2))
    await db.flush()


async def test_category_filters_newest_feed(client, db):
    await _seed(db)
    await _categories(db)
    assert await _ids(client, url="/api/v1/shorts?limit=20&category=female") == [102, 101]


async def test_category_filters_unseen_first_feed(client, db):
    await _seed(db)
    await _categories(db)
    await set_app_setting(db, "shorts.feed_unseen_first", "true")
    assert await _ids(client, url="/api/v1/shorts?limit=20&category=female") == [102, 101]


async def test_unknown_category_is_empty(client, db):
    await _seed(db)
    assert await _ids(client, url="/api/v1/shorts?limit=20&category=nope") == []


async def test_no_category_keeps_the_whole_feed(client, db):
    await _seed(db)
    await _categories(db)
    assert len(await _ids(client)) == 5
