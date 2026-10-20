import pytest
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.character.character import Character
from app.models.media.media import Media
from app.models.member.member import Member
from app.models.shorts.shorts import Shorts
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _seed(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, is_active=True, name="Vivian", handle="vivian_ai"))
    db.add(Media(id=1, media_type="video"))
    db.add(Shorts(id=100, character_id=1, media_id=1, caption="오늘 밤", sound="Midnight", like_count=3))
    await db.flush()


async def _seed_more_characters(db):
    # character_id 필터 검증용: 활성 캐릭터 하나 더 + 비활성 캐릭터 하나
    db.add(Character(id=2, is_active=True, name="Luna", handle="luna_ai"))
    db.add(Media(id=2, media_type="video"))
    db.add(Shorts(id=200, character_id=2, media_id=2, caption="새벽", sound="Dawn"))
    db.add(Character(id=3, is_active=False, name="Ghost", handle="ghost_ai"))
    db.add(Media(id=3, media_type="video"))
    db.add(Shorts(id=300, character_id=3, media_id=3, caption="숨김", sound="Hidden"))
    await db.flush()


async def _seed_many(db, *, count=10):
    """쇼츠 여러 편. 게스트 제한이 목록을 자르는지 보려면 3편보다 많아야 한다."""
    db.add(Character(id=1, is_active=True, name="Vivian", handle="vivian_ai"))
    for i in range(count):
        db.add(Media(id=i + 1, media_type="video"))
        db.add(Shorts(id=100 + i, character_id=1, media_id=i + 1, caption=f"{i}편"))
    await db.flush()


# ── 노출 순서 ─────────────────────────────────────────────────────
#
# 예전에는 `id` 내림차순, 즉 넣은 순서의 역순이 전부였다. `sort_order` 로 그것을
# 분리한다 — 큰 값이 먼저, 같으면 최신순.


async def test_order_is_newest_first_when_nobody_set_an_order(client, db):
    """컬럼이 생겼다고 기존 순서가 뒤집히면 안 된다. 기본값 0 이 그것을 보장한다."""
    await _seed_many(db, count=5)

    r = await client.get("/api/v1/shorts?limit=10")
    ids = [s["id"] for s in r.json()["shorts"]]
    assert ids == sorted(ids, reverse=True), "손대지 않았는데 최신순이 아니다"


async def test_higher_sort_order_comes_first(client, db):
    """맨 뒤에 넣은 편이라도 값을 올리면 맨 앞으로 온다."""
    await _seed_many(db, count=5)
    oldest = await db.get(Shorts, 100)
    oldest.sort_order = 1000
    await db.flush()

    r = await client.get("/api/v1/shorts?limit=10")
    assert r.json()["shorts"][0]["id"] == 100


async def test_negative_sort_order_sinks_to_the_bottom(client, db):
    """내리고 싶은 편은 음수를 준다."""
    await _seed_many(db, count=5)
    newest = await db.get(Shorts, 104)
    newest.sort_order = -1000
    await db.flush()

    r = await client.get("/api/v1/shorts?limit=10")
    assert r.json()["shorts"][-1]["id"] == 104


async def test_same_sort_order_falls_back_to_newest_first(client, db):
    await _seed_many(db, count=4)
    for sid in (100, 101):
        row = await db.get(Shorts, sid)
        row.sort_order = 500
    await db.flush()

    r = await client.get("/api/v1/shorts?limit=10")
    ids = [s["id"] for s in r.json()["shorts"]]
    # 500 짜리 둘이 먼저, 그 안에서 최신(101)이 앞.
    assert ids[:2] == [101, 100]


async def test_paging_does_not_skip_or_repeat_when_orders_are_mixed(client, db):
    """커서가 id 하나만 담으면 여기서 어긋난다 — 뒤쪽 큰 sort_order 가 새어 나온다."""
    await _seed_many(db, count=6)
    # 오래된 편들에 높은 값을 줘서 id 순서와 정렬 순서를 일부러 뒤집는다.
    for sid, order in ((100, 900), (101, 800), (102, 700)):
        row = await db.get(Shorts, sid)
        row.sort_order = order
    await db.flush()

    seen: list[int] = []
    cursor = None
    for _ in range(6):
        url = "/api/v1/shorts?limit=2" + (f"&cursor={cursor}" if cursor else "")
        body = (await client.get(url)).json()
        seen.extend(s["id"] for s in body["shorts"])
        cursor = body["next_cursor"]
        if not cursor:
            break

    assert len(seen) == len(set(seen)), f"같은 편이 두 번 나왔다: {seen}"
    assert sorted(seen) == [100, 101, 102, 103, 104, 105], f"빠진 편이 있다: {seen}"
    assert seen[:3] == [100, 101, 102], f"정렬값이 페이지를 넘어 지켜지지 않았다: {seen}"


# ── 게스트에게 목록을 자르지 않는다 ───────────────────────────────
#
# 예전에는 세 편으로 잘랐다. 그런데 앱의 격자는 목록이 짧으면 같은 편을 반복해 채워서,
# 세 편이 네 줄로 깔려 고장난 화면처럼 보였다. 시청 제한은 앱이 센다
# (iOS GuestShortsGate.limit = 3) — 목록을 보여 주는 것과 보게 해 주는 것은 다르다.


async def test_anonymous_gets_the_whole_list_not_three(client, db):
    await _seed_many(db, count=10)

    r = await client.get("/api/v1/shorts?limit=10")
    assert r.status_code == 200
    body = r.json()
    assert len(body["shorts"]) == 10, "게스트라고 목록을 잘랐다"
    assert body["guest_limited"] is True, "앱이 셀 수 있게 플래그는 켜져 있어야 한다"


async def test_guest_session_gets_the_whole_list_too(client, db):
    """토큰이 있는 게스트(status='guest')도 익명과 같은 목록을 받는다."""
    await _seed_many(db, count=10)
    db.add(Member(id=2, status="guest"))
    await db.flush()

    r = await client.get("/api/v1/shorts?limit=10", headers=_auth(2))
    assert r.status_code == 200
    body = r.json()
    assert len(body["shorts"]) == 10
    assert body["guest_limited"] is True


async def test_guest_keeps_the_cursor_for_the_next_page(client, db):
    """게스트에게 next_cursor 를 지우면 스크롤이 첫 장에서 멈춘다."""
    await _seed_many(db, count=10)

    r = await client.get("/api/v1/shorts?limit=5")
    assert len(r.json()["shorts"]) == 5
    assert r.json()["next_cursor"], "다음 장으로 갈 커서가 없다"


async def test_member_is_not_flagged_as_guest_limited(client, db):
    await _seed_many(db, count=10)
    db.add(Member(id=1, status="active"))
    await db.flush()

    r = await client.get("/api/v1/shorts?limit=10", headers=_auth(1))
    assert len(r.json()["shorts"]) == 10
    assert r.json()["guest_limited"] is False


async def test_list_shorts_anonymous(client, db):
    await _seed(db)
    r = await client.get("/api/v1/shorts?limit=10")
    assert r.status_code == 200
    item = r.json()["shorts"][0]
    assert item["id"] == 100
    assert item["character_name"] == "Vivian"
    assert item["like_count"] == 3
    assert item["liked"] is False
    assert item["is_paid"] is False
    assert item["unlock_cost"] is None


async def test_paid_short_exposes_lock_metadata_without_hiding_media(client, db):
    await _seed(db)
    row = await db.get(Shorts, 100)
    row.access_tier = "paid"
    row.unlock_cost = 30
    await db.flush()

    item = (await client.get("/api/v1/shorts?limit=10")).json()["shorts"][0]
    assert item["is_paid"] is True
    assert item["unlock_cost"] == 30
    assert item["media_id"] == 1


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


# ── 웹: 유료 편을 무료 3~4편마다 하나씩 ─────────────────────────
#
# 정렬 그대로면 한꺼번에 올린 유료 편이 줄지어 나와 피드 첫 줄이 자물쇠 벽이 된다.
# 웹 전체 피드만 섞는다 — 앱과 프로필(캐릭터별) 목록은 예전 순서다.

WEB = {"X-Client-Platform": "web"}


async def _seed_paid_block(db, *, free=20, paid=4):
    """유료 편이 맨 앞에 몰린 피드. id 가 클수록 최신이라 유료가 먼저 나온다."""
    db.add(Character(id=1, is_active=True, name="Vivian", handle="vivian_ai"))
    sid = 100
    for _ in range(free):
        db.add(Media(id=sid, media_type="video"))
        db.add(Shorts(id=sid, character_id=1, media_id=sid))
        sid += 1
    for _ in range(paid):
        db.add(Media(id=sid, media_type="video"))
        db.add(Shorts(id=sid, character_id=1, media_id=sid, access_tier="paid", unlock_cost=10))
        sid += 1
    await db.flush()


async def _walk(client, *, limit, headers, extra=""):
    seen, cursor = [], None
    for _ in range(50):
        url = f"/api/v1/shorts?limit={limit}{extra}" + (f"&cursor={cursor}" if cursor else "")
        body = (await client.get(url, headers=headers)).json()
        seen.extend(body["shorts"])
        cursor = body["next_cursor"]
        if not cursor:
            return seen
    raise AssertionError("끝나지 않는다")


async def test_web_feed_spreads_paid_between_free(client, db):
    await _seed_paid_block(db)

    items = await _walk(client, limit=50, headers=WEB)
    flags = [s["is_paid"] for s in items]
    assert len(items) == 24
    assert not flags[0], "웹 피드가 유료로 시작한다"
    runs, run = [], 0
    for paid in flags:
        if paid:
            runs.append(run)
            run = 0
        else:
            run += 1
    assert len(runs) == 4
    assert all(r in (3, 4) for r in runs), f"유료 앞 무료 편 수가 3~4 가 아니다: {flags}"
    # 잠긴 편은 여전히 원본을 안 준다.
    assert all(s["video_url"] is None for s in items if s["is_paid"])


async def test_web_feed_pages_without_skips_or_repeats(client, db):
    await _seed_paid_block(db, free=13, paid=5)

    whole = [s["id"] for s in await _walk(client, limit=50, headers=WEB)]
    paged = [s["id"] for s in await _walk(client, limit=3, headers=WEB)]
    assert paged == whole
    assert len(set(paged)) == 18


async def test_app_feed_order_is_unchanged(client, db):
    await _seed_paid_block(db)

    ids = [s["id"] for s in await _walk(client, limit=50, headers={})]
    assert ids == sorted(ids, reverse=True), "앱 피드 순서가 바뀌었다"


async def test_web_character_feed_order_is_unchanged(client, db):
    await _seed_paid_block(db)

    ids = [s["id"] for s in await _walk(client, limit=50, headers=WEB, extra="&character_id=1")]
    assert ids == sorted(ids, reverse=True), "프로필 목록 순서가 바뀌었다"


async def test_web_feed_accepts_an_old_cursor(client, db):
    """배포 직전에 받아 둔 예전 커서여도 400 이 아니다 — 처음부터 섞어 준다."""
    await _seed_paid_block(db)
    from app.services.common.cursor import encode_cursor

    old = encode_cursor({"sort_order": 0, "id": 110})
    r = await client.get(f"/api/v1/shorts?limit=5&cursor={old}", headers=WEB)
    assert r.status_code == 200
    assert len(r.json()["shorts"]) == 5


@pytest.mark.parametrize("locale,name,caption", [
    ("en", "Seoyeon Lee", "Tonight"), ("ja", "イ・ソヨン", "今夜"),
    ("hi", "ली सोयॉन", "आज रात"), ("es", "Seoyeon Lee", "Esta noche"),
])
async def test_shorts_localizes_character_name_and_caption_without_changing_media(client, db, locale, name, caption):
    await _seed(db)
    db.add(CharacterProfileCard(character_id=1, locale=locale, name=name))
    await db.flush()
    original = (await client.get("/api/v1/shorts")).json()["shorts"][0]
    response = await client.get("/api/v1/shorts", params={"locale": locale})
    assert response.status_code == 200
    translated = response.json()["shorts"][0]
    assert translated["character_name"] == name
    assert translated["id"] == original["id"]
    assert translated["caption"] == caption
    assert translated["locked"] == original["locked"]


async def test_shorts_locale_uses_account_and_query_without_saving_it(client, db):
    await _seed(db)
    member = await db.get(Member, 1)
    member.preferred_locale = "ja-JP"
    db.add(CharacterProfileCard(character_id=1, locale="ja", name="イ・ソヨン"))
    db.add(CharacterProfileCard(character_id=1, locale="ko", name="이서연"))
    await db.flush()
    assert (await client.get("/api/v1/shorts", headers=_auth(1))).json()["shorts"][0]["character_name"] == "イ・ソヨン"
    assert (await client.get("/api/v1/shorts", headers=_auth(1), params={"locale": "ko"})).json()["shorts"][0]["character_name"] == "이서연"
    await db.refresh(member)
    assert member.preferred_locale == "ja-JP"
    assert (await client.get("/api/v1/shorts", params={"locale": "en"})).json()["shorts"][0]["character_name"] == "이서연"
    assert (await client.get("/api/v1/shorts", params={"locale": "fr"})).status_code == 422
