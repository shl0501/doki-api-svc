"""홈 순위(`sort=popular`)·새로 온 순(`sort=new`)·오늘의 만남 배너.

순위는 이번 주 통화 수로 매기고 지난주와 비교한다. 스위치(`home.ranking_enabled`,
`home.daily_meet_enabled`)가 꺼져 있으면 옛 응답과 같아야 한다 — 옛 앱·웹이 이 목록을 쓴다.
"""

from datetime import datetime, timedelta, timezone

from app.models.character.character import Character
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.member.member_character import MemberCharacter
from app.models.chatting.video_chatting import VideoChatting
from app.models.home.home_banner import HomeBanner
from app.models.member.member import Member
from app.services.character.ranking import daily_pick
from tests.app_settings_seed import delete_app_setting, set_app_setting

NOW = datetime.now(timezone.utc)
_call_id = 1000


async def _seed(db):
    db.add(Member(id=1, status="active"))
    for cid, name in ((1, "A"), (2, "B"), (3, "C"), (4, "D")):
        db.add(Character(id=cid, is_active=True, name=name, handle=name.lower(), tagline=f"{name} 소개"))
    await db.flush()


async def _calls(db, character_id, n, *, days_ago):
    """[character_id] 와 [days_ago] 일 전에 시작한 통화 [n] 건."""
    global _call_id
    pair = await db.get(MemberCharacter, character_id)
    if pair is None:
        pair = MemberCharacter(id=character_id, member_id=1, character_id=character_id)
        db.add(pair)
        await db.flush()
    for _ in range(n):
        _call_id += 1
        db.add(VideoChatting(
            id=_call_id, member_id=1, character_id=character_id, member_character_id=pair.id,
            status="ended", started_at=NOW - timedelta(days=days_ago),
        ))
    await db.flush()


async def _list(client, query=""):
    r = await client.get(f"/api/v1/characters?limit=50{query}")
    assert r.status_code == 200, r.text
    return r.json()


async def _ids(client, query=""):
    return [c["id"] for c in (await _list(client, query))["characters"]]


# ── 스위치가 꺼져 있으면 예전 그대로 ─────────────────────────────


async def test_no_sort_is_unchanged_and_has_no_rank(client, db):
    await _seed(db)
    await set_app_setting(db, "home.ranking_enabled", "true")
    body = await _list(client)
    assert [c["id"] for c in body["characters"]] == [1, 2, 3, 4]
    assert all(c["rank"] is None and c["rank_change"] is None for c in body["characters"])


async def test_popular_with_switch_off_keeps_old_order_without_rank(client, db):
    await _seed(db)
    await _calls(db, 3, 5, days_ago=1)
    body = await _list(client, "&sort=popular")
    assert [c["id"] for c in body["characters"]] == [1, 2, 3, 4]
    assert all(c["rank"] is None for c in body["characters"])


async def test_missing_switch_row_means_off(client, db):
    await _seed(db)
    await _calls(db, 3, 5, days_ago=1)
    await delete_app_setting(db, "home.ranking_enabled")
    body = await _list(client, "&sort=popular")
    assert [c["id"] for c in body["characters"]] == [1, 2, 3, 4]


# ── 순위 ─────────────────────────────────────────────────────


async def test_popular_ranks_by_this_week_calls(client, db):
    await _seed(db)
    await set_app_setting(db, "home.ranking_enabled", "true")
    await _calls(db, 3, 5, days_ago=1)
    await _calls(db, 1, 2, days_ago=3)
    await _calls(db, 4, 9, days_ago=10)  # 지난주 — 이번 주 순위에는 안 들어간다

    body = await _list(client, "&sort=popular")
    cards = body["characters"]
    # 3(5건) > 1(2건) > 동률 0건: 지난주가 많은 4 > 같으면 id 큰 2
    assert [c["id"] for c in cards] == [3, 1, 4, 2]
    assert [c["rank"] for c in cards] == [1, 2, 3, 4]
    assert body["next_cursor"] is None


async def test_rank_change_compares_with_last_week(client, db):
    await _seed(db)
    await set_app_setting(db, "home.ranking_enabled", "true")
    # 지난주: 4(3) > 3(2) > 1(1). 이번 주: 3(5) > 1(2) > 4(1)
    await _calls(db, 4, 3, days_ago=9)
    await _calls(db, 3, 2, days_ago=9)
    await _calls(db, 1, 1, days_ago=9)
    await _calls(db, 3, 5, days_ago=1)
    await _calls(db, 1, 2, days_ago=2)
    await _calls(db, 4, 1, days_ago=2)

    cards = {c["id"]: c for c in (await _list(client, "&sort=popular"))["characters"]}
    assert cards[3]["rank"] == 1 and cards[3]["rank_change"] == 1   # 2위 → 1위
    assert cards[1]["rank"] == 2 and cards[1]["rank_change"] == 1   # 3위 → 2위
    assert cards[4]["rank"] == 3 and cards[4]["rank_change"] == -2  # 1위 → 3위
    assert cards[2]["rank_change"] is None                           # 지난주 통화 없음


async def test_calls_older_than_two_weeks_count_nowhere(client, db):
    await _seed(db)
    await set_app_setting(db, "home.ranking_enabled", "true")
    await _calls(db, 2, 50, days_ago=20)
    cards = (await _list(client, "&sort=popular"))["characters"]
    assert cards[0]["id"] == 4  # 모두 0건 → id 큰 순
    assert all(c["rank_change"] is None for c in cards)


async def test_ranking_respects_category_filter(client, db):
    from app.models.character.character_category import CharacterCategory, CharacterCategoryMember

    await _seed(db)
    await set_app_setting(db, "home.ranking_enabled", "true")
    db.add(CharacterCategory(id=1, key="female", labels={"ko": "여자"}, sort_order=1, is_active=True))
    await db.flush()
    db.add_all([CharacterCategoryMember(category_id=1, character_id=1), CharacterCategoryMember(category_id=1, character_id=2)])
    await _calls(db, 3, 9, days_ago=1)  # 칩 밖
    await _calls(db, 2, 1, days_ago=1)
    await db.flush()

    cards = (await _list(client, "&sort=popular&category=female"))["characters"]
    assert [(c["id"], c["rank"]) for c in cards] == [(2, 1), (1, 2)]


async def test_ranking_keeps_hidden_and_inactive_out(client, db):
    await _seed(db)
    await set_app_setting(db, "home.ranking_enabled", "true")
    db.add(Character(id=5, is_active=False, name="Off", handle="off"))
    await db.flush()
    await _calls(db, 5, 9, days_ago=1)
    await set_app_setting(db, "character.hidden_ids", "2")
    ids = await _ids(client, "&sort=popular")
    assert 5 not in ids and 2 not in ids


async def test_new_sort_is_newest_first_and_pages(client, db):
    await _seed(db)
    assert await _ids(client, "&sort=new") == [4, 3, 2, 1]
    first = (await client.get("/api/v1/characters?limit=2&sort=new")).json()
    assert [c["id"] for c in first["characters"]] == [4, 3]
    second = (await client.get(f"/api/v1/characters?limit=2&sort=new&cursor={first['next_cursor']}")).json()
    assert [c["id"] for c in second["characters"]] == [2, 1]
    assert second["next_cursor"] is None


async def test_unknown_sort_is_rejected(client, db):
    await _seed(db)
    assert (await client.get("/api/v1/characters?sort=weird")).status_code == 422


# ── 오늘의 만남 ───────────────────────────────────────────────


async def _banners(client, locale="ko"):
    r = await client.get(f"/api/v1/home/banners?locale={locale}")
    assert r.status_code == 200, r.text
    return r.json()["banners"]


async def test_daily_meet_off_adds_nothing(client, db):
    await _seed(db)
    assert await _banners(client) == []


async def test_daily_meet_is_second_after_first_banner(client, db):
    await _seed(db)
    await set_app_setting(db, "home.daily_meet_enabled", "true")
    for bid in (1, 2):
        db.add(HomeBanner(id=bid, texts={"ko": {"title": f"배너{bid}"}}, sort_order=bid, link_type="none"))
    await db.flush()

    body = await _banners(client)
    assert [b["id"] for b in body] == [1, -1, 2]
    daily = body[1]
    picked = daily_pick([1, 2, 3, 4])
    assert daily["badge"] == "오늘의 만남"
    assert daily["title"] == {1: "A", 2: "B", 3: "C", 4: "D"}[picked]
    assert daily["subtitle"].endswith("소개")
    assert daily["link"] == {"type": "character", "value": str(picked)}


async def test_daily_meet_alone_and_localized(client, db):
    await _seed(db)
    await set_app_setting(db, "home.daily_meet_enabled", "true")
    await set_app_setting(db, "home.daily_meet_ids", "2")
    db.add(CharacterProfileCard(character_id=2, locale="en", name="Bee", tagline="B intro"))
    await db.flush()

    body = await _banners(client, "en")
    assert len(body) == 1
    assert body[0]["badge"] == "Today's pick"
    assert body[0]["title"] == "Bee" and body[0]["subtitle"] == "B intro"


async def test_daily_meet_skips_when_pool_has_nobody_listed(client, db):
    await _seed(db)
    await set_app_setting(db, "home.daily_meet_enabled", "true")
    await set_app_setting(db, "home.daily_meet_ids", "2")
    await set_app_setting(db, "character.hidden_ids", "2")
    assert await _banners(client) == []


async def test_daily_meet_bad_setting_does_not_break_banners(client, db):
    await _seed(db)
    db.add(HomeBanner(id=1, texts={"ko": {"title": "배너"}}, link_type="none"))
    await db.flush()
    await set_app_setting(db, "home.daily_meet_enabled", "yes")  # 틀린 값
    assert [b["id"] for b in await _banners(client)] == [1]


def test_daily_pick_rotates_by_korean_date():
    ids = [7, 3, 5]
    day1 = datetime(2026, 11, 1, 14, 59, tzinfo=timezone.utc)  # 한국 23:59
    day2 = datetime(2026, 11, 1, 15, 0, tzinfo=timezone.utc)   # 한국 다음 날 00:00
    assert daily_pick(ids, now=day1) != daily_pick(ids, now=day2)
    assert daily_pick(ids, now=day1) == daily_pick(list(reversed(ids)), now=day1)
    assert daily_pick([], now=day1) is None
