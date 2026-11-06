"""홈 배너와 홈 캐릭터 카드 칸.

배너를 앱에 박지 않는 이유는 배너를 바꿀 때마다 심사를 받지 않으려는 것이다. 그래서 운영 API 로
바꾼 값이 다음 앱 요청에 그대로 나오는지, 기간·언어·노출 규칙이 맞는지를 본다.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.home.home_banner import HomeBanner
from tests.app_settings_seed import set_app_setting

ADMIN_TOKEN = "admin-banner-test-token-0123456789"
ADMIN = {"X-Admin-Token": ADMIN_TOKEN}
NOW = datetime.now(timezone.utc)


@pytest.fixture(autouse=True)
def admin_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_token", ADMIN_TOKEN, raising=False)


def _banner(bid, title, **kw):
    return HomeBanner(
        id=bid,
        texts={"ko": {"badge": "새 캐릭터", "title": title, "subtitle": "24세 · 아이돌"}},
        link_type=kw.pop("link_type", "character"),
        link_value=kw.pop("link_value", "9"),
        **kw,
    )


async def _banners(client, locale="ko"):
    return (await client.get(f"/api/v1/home/banners?locale={locale}")).json()["banners"]


async def test_lists_live_banners_in_order(client, db):
    db.add(_banner(1, "둘째", sort_order=20, image_url="https://cdn.test/b1.jpg"))
    db.add(_banner(2, "첫째", sort_order=10, link_type="url", link_value="https://dokilabs.com"))
    db.add(_banner(3, "꺼짐", is_active=False))
    db.add(_banner(4, "아직", starts_at=NOW + timedelta(days=1)))
    db.add(_banner(5, "끝남", ends_at=NOW - timedelta(minutes=1)))
    await db.flush()

    body = await _banners(client)

    assert [b["title"] for b in body] == ["첫째", "둘째"]
    assert body[1] == {
        "id": 1, "badge": "새 캐릭터", "title": "둘째", "subtitle": "24세 · 아이돌",
        "image_url": "https://cdn.test/b1.jpg", "link": {"type": "character", "value": "9"},
    }
    assert body[0]["link"] == {"type": "url", "value": "https://dokilabs.com"}


async def test_banner_text_falls_back_to_korean(client, db):
    row = _banner(1, "한국어")
    row.texts = {**row.texts, "en": {"title": "English"}}
    db.add(row)
    db.add(_banner(2, "한국어만"))
    await db.flush()

    assert [b["title"] for b in await _banners(client, "en")] == ["English", "한국어만"]
    assert [b["title"] for b in await _banners(client, "ja")] == ["한국어", "한국어만"]


async def test_country_banners_show_only_in_their_country(client, db):
    # 나라별 배너(190): 한국 행, 그 밖의 나라 행(한국을 뺀다), 나라 제한 없는 행.
    db.add(_banner(1, "한국", countries=["KR"], link_type="subscription", link_value=None))
    db.add(_banner(2, "그 밖", excluded_countries=["KR"], link_type="subscription", link_value=None))
    db.add(_banner(3, "어디서나"))
    await db.flush()

    async def titles(country):
        rows = (await client.get("/api/v1/home/banners?locale=ko", headers={"CloudFront-Viewer-Country": country})).json()
        return [b["title"] for b in rows["banners"]]

    assert await titles("KR") == ["한국", "어디서나"]
    assert await titles("jp") == ["그 밖", "어디서나"]
    first = (await client.get("/api/v1/home/banners?locale=ko", headers={"CloudFront-Viewer-Country": "KR"})).json()
    assert first["banners"][0]["link"] == {"type": "subscription", "value": None}


async def test_admin_creates_and_retires_banner_without_release(client, db):
    r = await client.post(
        "/api/v1/admin/content/banners",
        json={
            "texts": {"ko": {"badge": "새 기능", "title": "모닝콜이 생겼어요"}},
            "link_type": "explore",
        },
        headers=ADMIN,
    )
    assert r.status_code == 201
    bid = r.json()["id"]
    assert [b["title"] for b in await _banners(client)] == ["모닝콜이 생겼어요"]

    r = await client.patch(f"/api/v1/admin/content/banners/{bid}", json={"is_active": False}, headers=ADMIN)
    assert r.status_code == 200
    assert await _banners(client) == []
    listed = (await client.get("/api/v1/admin/content/banners", headers=ADMIN)).json()
    assert [b["is_active"] for b in listed] == [False]


async def test_admin_rejects_banner_without_korean_title_or_bad_period(client, db):
    r = await client.post(
        "/api/v1/admin/content/banners", json={"texts": {"en": {"title": "x"}}}, headers=ADMIN
    )
    assert r.status_code == 422
    r = await client.post(
        "/api/v1/admin/content/banners",
        json={
            "texts": {"ko": {"title": "x"}},
            "starts_at": NOW.isoformat(),
            "ends_at": (NOW - timedelta(days=1)).isoformat(),
        },
        headers=ADMIN,
    )
    assert r.status_code == 422
    assert (await client.get("/api/v1/admin/content/banners")).status_code == 401


async def test_character_cards_carry_tagline_age_job_and_new_badge(client, db):
    db.add(Character(id=9, name="남규리", age="24", job="아이돌", tagline="사인 한 장의 시간에", is_active=True))
    db.add(Character(id=2, name="이서연", age="21", is_active=True))
    db.add(CharacterProfileCard(character_id=9, locale="en", name="Gyuri", tagline="One signature", job="Idol"))
    await db.flush()
    await set_app_setting(db, "home.new_character_ids", "9")

    ko = {c["id"]: c for c in (await client.get("/api/v1/characters?locale=ko")).json()["characters"]}
    en = {c["id"]: c for c in (await client.get("/api/v1/characters?locale=en")).json()["characters"]}

    assert (ko[9]["tagline"], ko[9]["age"], ko[9]["job"], ko[9]["badge"]) == ("사인 한 장의 시간에", "24", "아이돌", "NEW")
    assert (en[9]["tagline"], en[9]["job"]) == ("One signature", "Idol")
    assert (ko[2]["tagline"], ko[2]["job"], ko[2]["badge"]) == (None, None, None)
