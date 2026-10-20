import pytest
from sqlalchemy import select

from app.models.character.character import Character
from app.models.character.character_media import CharacterMedia
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.character.character_swipe import CharacterSwipe
from app.models.media.file_store import FileStore
from app.models.media.media import Media
from app.models.member.member import Member
from app.services.auth import create_access_token
from app.services.media.tags import set_media_tags


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _add_media(db, character_id, usage_type, key, media_type="video"):
    m = Media(media_type=media_type, status="ready")
    db.add(m)
    await db.flush()
    db.add(FileStore(media_id=m.id, variant_type="original", key=key, size_byte=1))
    db.add(CharacterMedia(character_id=character_id, media_id=m.id, usage_type=usage_type, content_order=0))
    await db.flush()
    return m


async def _make_explore_char(db, cid, name, *, tags=None, photo=False):
    db.add(Character(id=cid, name=name, handle=name.lower(), age="21", is_active=True))
    await db.flush()
    vm = await _add_media(db, cid, "explore_video", f"api-svc/characters/{cid}/profile/vid{cid}/original.mp4")
    if tags:
        await set_media_tags(db, vm.id, tags)
    if photo:
        await _add_media(db, cid, "profile_photo", f"api-svc/characters/{cid}/profile/pic{cid}/original.png", media_type="image")
    await db.flush()


async def test_explore_returns_only_characters_with_explore_video(client, db):
    await _make_explore_char(db, 1, "Minji", tags=["청순", "흑발"], photo=True)
    # explore_video 없는 캐릭터(사진만)는 피드에서 제외
    db.add(Character(id=2, name="NoVideo"))
    await db.flush()
    await _add_media(db, 2, "profile_photo", "api-svc/characters/2/profile/x/original.png", media_type="image")

    r = await client.get("/api/v1/explore")
    assert r.status_code == 200
    body = r.json()
    ids = [c["id"] for c in body["characters"]]
    assert ids == [1]
    card = body["characters"][0]
    assert card["name"] == "Minji"
    assert card["age"] == "21"
    assert "vid1" in card["profile_video_url"]
    assert "pic1" in card["profile_photo_url"]
    assert set(card["tags"]) == {"청순", "흑발"}


async def test_explore_card_photo_thumbnail_prefers_thumb_and_falls_back_to_original(client, db):
    """카드용 축소본: thumb 변형이 있으면 그것, 없으면 원본, 사진이 없으면 null.
    원본(profile_photo_url)은 그대로 원본이다 — 앱이 포스터로 크게 쓴다."""
    await _make_explore_char(db, 1, "WithThumb", photo=True)
    await _make_explore_char(db, 2, "NoThumb", photo=True)
    await _make_explore_char(db, 3, "NoPhoto")
    photo_media = await db.scalar(
        select(CharacterMedia.media_id).where(
            CharacterMedia.character_id == 1, CharacterMedia.usage_type == "profile_photo"
        )
    )
    db.add(FileStore(media_id=photo_media, variant_type="thumb",
                     key="api-svc/characters/1/profile/pic1/thumb.jpg", size_byte=1))
    await db.flush()

    cards = {c["id"]: c for c in (await client.get("/api/v1/explore")).json()["characters"]}
    assert cards[1]["profile_photo_url"].endswith("pic1/original.png")
    assert cards[1]["profile_photo_thumbnail_url"].endswith("pic1/thumb.jpg")
    assert cards[2]["profile_photo_thumbnail_url"] == cards[2]["profile_photo_url"]
    assert cards[2]["profile_photo_url"].endswith("pic2/original.png")
    assert cards[3]["profile_photo_url"] is None
    assert cards[3]["profile_photo_thumbnail_url"] is None


async def test_explore_paginates(client, db):
    for i in range(1, 6):
        await _make_explore_char(db, i, f"C{i}")
    first = (await client.get("/api/v1/explore?limit=2")).json()
    assert len(first["characters"]) == 2
    assert first["next_cursor"]
    second = (await client.get(f"/api/v1/explore?limit=2&cursor={first['next_cursor']}")).json()
    ids1 = {c["id"] for c in first["characters"]}
    ids2 = {c["id"] for c in second["characters"]}
    assert ids1.isdisjoint(ids2)


async def test_swipe_records_and_is_idempotent(client, db):
    await _make_explore_char(db, 1, "Minji")
    db.add(Member(id=1, status="active"))
    await db.flush()

    r = await client.post("/api/v1/explore/1/swipe", headers=_auth(1), json={"action": "defer"})
    assert r.status_code == 200
    assert r.json() == {"character_id": 1, "action": "defer"}

    # 다시 스와이프 → action 갱신(upsert), 중복 행 없음
    r2 = await client.post("/api/v1/explore/1/swipe", headers=_auth(1), json={"action": "reject"})
    assert r2.json()["action"] == "reject"
    rows = (await db.scalars(
        __import__("sqlalchemy").select(CharacterSwipe).where(CharacterSwipe.member_id == 1)
    )).all()
    assert len(rows) == 1
    assert rows[0].action == "reject"


async def test_swipe_requires_auth(client, db):
    await _make_explore_char(db, 1, "Minji")
    r = await client.post("/api/v1/explore/1/swipe", json={"action": "defer"})
    assert r.status_code == 401


async def test_swipe_missing_character_404(client, db):
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.post("/api/v1/explore/999/swipe", headers=_auth(1), json={"action": "defer"})
    assert r.status_code == 404


async def test_swipe_invalid_action_422(client, db):
    await _make_explore_char(db, 1, "Minji")
    db.add(Member(id=1, status="active"))
    await db.flush()
    r = await client.post("/api/v1/explore/1/swipe", headers=_auth(1), json={"action": "nope"})
    assert r.status_code == 422


async def test_explore_excludes_inactive_characters(client, db):
    """내린 캐릭터는 탐색 영상이 남아 있어도 피드에 나오지 않는다. 목록·쇼츠와 같다."""
    await _make_explore_char(db, 1, "Live")
    await _make_explore_char(db, 2, "Retired")
    retired = await db.get(Character, 2)
    retired.is_active = False
    await db.flush()

    body = (await client.get("/api/v1/explore")).json()

    assert [c["id"] for c in body["characters"]] == [1]


async def test_explore_excludes_hidden_characters(client, db):
    from tests.app_settings_seed import set_app_setting

    await _make_explore_char(db, 1, "Shown")
    await _make_explore_char(db, 2, "Hidden")
    await set_app_setting(db, "character.hidden_ids", "2")

    body = (await client.get("/api/v1/explore")).json()

    assert [c["id"] for c in body["characters"]] == [1]


async def test_explore_tags_come_from_profile_card_by_locale_with_fallback(client, db):
    """태그는 요청 언어 카드 → 한국어 카드 → 영상 media_tag 순이다."""
    await _make_explore_char(db, 1, "Seoyeon", tags=["영상태그"])
    await _make_explore_char(db, 2, "Sera", tags=["영상태그"])
    await _make_explore_char(db, 3, "Haeun", tags=["영상태그"])
    db.add(CharacterProfileCard(character_id=1, locale="ko", tags=["다정함", "필름카메라"]))
    db.add(CharacterProfileCard(character_id=1, locale="en", tags=["gentle", "film camera"]))
    db.add(CharacterProfileCard(character_id=2, locale="ko", tags=["파티피플"]))
    db.add(CharacterProfileCard(character_id=2, locale="en", tags=None))
    await db.flush()

    def tags(body):
        return {c["id"]: c["tags"] for c in body["characters"]}

    korean = (await client.get("/api/v1/explore")).json()
    assert tags(korean) == {1: ["다정함", "필름카메라"], 2: ["파티피플"], 3: ["영상태그"]}

    english = (await client.get("/api/v1/explore", params={"locale": "en"})).json()
    assert tags(english) == {1: ["gentle", "film camera"], 2: ["파티피플"], 3: ["영상태그"]}

    assert (await client.get("/api/v1/explore", params={"locale": "fr"})).status_code == 422


async def test_explore_tags_use_account_selection_without_saving_query_override(client, db):
    await _make_explore_char(db, 1, "Seoyeon")
    db.add(CharacterProfileCard(character_id=1, locale="ko", tags=["다정함"]))
    db.add(CharacterProfileCard(character_id=1, locale="ja", tags=["癒し系"]))
    member = Member(id=1, status="active", preferred_locale="ja-JP")
    db.add(member)
    await db.flush()

    body = (await client.get("/api/v1/explore", headers=_auth(1))).json()
    assert body["characters"][0]["tags"] == ["癒し系"]
    # 쿼리가 회원 설정보다 앞선다.
    body = (await client.get("/api/v1/explore", headers=_auth(1), params={"locale": "ko"})).json()
    assert body["characters"][0]["tags"] == ["다정함"]
    await db.refresh(member)
    assert member.preferred_locale == "ja-JP"
    body = (await client.get("/api/v1/explore", headers=_auth(1))).json()
    assert body["characters"][0]["tags"] == ["癒し系"]


@pytest.mark.parametrize("member_id", [None, 999])
async def test_public_explore_without_member_uses_korean(client, db, member_id):
    await _make_explore_char(db, 1, "Seoyeon")
    db.add(CharacterProfileCard(character_id=1, locale="ko", tags=["다정함"]))
    db.add(CharacterProfileCard(character_id=1, locale="hi", tags=["स्नेही"]))
    await db.flush()
    headers = {} if member_id is None else _auth(member_id)

    response = await client.get("/api/v1/explore", headers=headers)
    assert response.status_code == 200
    assert response.json()["characters"][0]["tags"] == ["다정함"]


async def test_web_explore_shows_new_characters_and_photo_cards_but_not_hidden(client, db):
    """웹: 켜지 않은 새 캐릭터·탐색 영상이 없는 캐릭터도 싣는다(사진 카드·빈 카드).
    `hidden_ids` 는 웹도 뺀다. 앱: explore_video 가 있는 켠 캐릭터만(바뀌지 않았다)."""
    from tests.app_settings_seed import set_app_setting

    await _make_explore_char(db, 2, "Live")
    # 내렸고 탐색 영상도 있다(유이·정다은처럼) — hidden_ids 에 든다.
    db.add(Character(id=3, name="Yui", handle="yui", is_active=False))
    await db.flush()
    await _add_media(db, 3, "explore_video", "api-svc/characters/3/profile/v3/original.mp4")
    # 켰지만 탐색 영상이 없고 사진만 있다(남규리처럼).
    db.add(Character(id=9, name="Gyuri", handle="gyuri", is_active=True, call_enabled=False))
    await db.flush()
    await _add_media(db, 9, "profile_photo", "api-svc/characters/9/profile/p9/original.png", media_type="image")
    # 등록만 하고 켜지 않은 새 캐릭터, 사진만 있다(강하린처럼).
    db.add(Character(id=10, name="Harin", handle="kang-harin", is_active=False, call_enabled=False))
    await db.flush()
    await _add_media(db, 10, "profile_photo", "api-svc/characters/10/profile/p10/original.png", media_type="image")
    # 새 캐릭터, 미디어가 하나도 없다.
    db.add(Character(id=12, name="Seorin", handle="yoon-seorin", is_active=False, call_enabled=False))
    # 통화 플래그만 꺼져 있고 대화가 활성화된 캐릭터는 웹에서 통화할 수 있다.
    db.add(Character(id=13, name="Ready", handle="ready", is_active=False, call_enabled=False, chat_enabled=True))
    await db.flush()
    await set_app_setting(db, "character.hidden_ids", "1,3")

    web = (await client.get("/api/v1/explore", headers={"X-Client-Platform": "web"})).json()
    assert [c["id"] for c in web["characters"]] == [2, 9, 10, 12, 13]
    by_id = {c["id"]: c for c in web["characters"]}
    assert by_id[10]["profile_video_url"] is None
    assert "p10" in by_id[10]["profile_photo_url"]
    assert by_id[10]["call_enabled"] is False
    assert by_id[13]["call_enabled"] is True
    assert by_id[12]["profile_video_url"] is None
    assert by_id[12]["profile_photo_url"] is None
    assert by_id[12]["variants"] == {}

    for headers in ({}, {"X-Client-Platform": "ios"}):
        app = (await client.get("/api/v1/explore", headers=headers)).json()
        assert [c["id"] for c in app["characters"]] == [2]

    # 안드로이드는 `android.all_characters_enabled`(처음 값 true)가 켜져 있으면 웹과 같다.
    android = (await client.get("/api/v1/explore", headers={"X-Client-Platform": "android"})).json()
    assert [c["id"] for c in android["characters"]] == [2, 9, 10, 12, 13]
    android_by_id = {c["id"]: c for c in android["characters"]}
    assert android_by_id[10]["profile_video_url"] is None
    assert android_by_id[13]["call_enabled"] is True
    # 끄면 예전 앱 규칙으로 돌아간다.
    await set_app_setting(db, "android.all_characters_enabled", "false")
    android_off = (await client.get("/api/v1/explore", headers={"X-Client-Platform": "android"})).json()
    assert [c["id"] for c in android_off["characters"]] == [2]


async def test_web_explore_lists_inactive_adult_characters_only_on_web(client, db):
    """내린 성인 등급 캐릭터도 웹에는 나오고, 앱에는 등급 때문에 여전히 안 나온다."""
    await _make_explore_char(db, 1, "Live")
    db.add(Character(id=2, name="Adult", handle="adult", is_active=False, audience_rating="ADULT"))
    await db.flush()

    web = (await client.get("/api/v1/explore", headers={"X-Client-Platform": "web"})).json()
    assert [c["id"] for c in web["characters"]] == [1, 2]
    app = (await client.get("/api/v1/explore", headers={"X-Client-Platform": "ios"})).json()
    assert [c["id"] for c in app["characters"]] == [1]


@pytest.mark.parametrize("locale,name,job", [
    ("en", "Seoyeon Lee", "Photography student"),
    ("ja", "イ・ソヨン", "写真学科の学生"),
    ("hi", "ली सोयॉन", "फ़ोटोग्राफ़ी की छात्रा"),
    ("es", "Seoyeon Lee", "Estudiante de fotografía"),
])
async def test_explore_localizes_public_profile_fields_with_per_field_fallback(client, db, locale, name, job):
    await _make_explore_char(db, 1, "이서연")
    await _make_explore_char(db, 2, "번역 없는 캐릭터")
    character = await db.get(Character, 1)
    character.job = "사진학과 학생"
    character.likes = "야구"
    db.add(CharacterProfileCard(character_id=1, locale="ko", description="한국어 소개"))
    db.add(CharacterProfileCard(character_id=1, locale=locale, name=name, job=job, hobby="film camera"))
    await db.flush()
    response = await client.get("/api/v1/explore", params={"locale": locale})
    assert response.status_code == 200
    cards = {card["id"]: card for card in response.json()["characters"]}
    assert cards[1]["name"] == name
    assert cards[1]["job"] == job
    assert cards[1]["hobby"] == "film camera"
    assert cards[1]["description"] == "한국어 소개"
    assert cards[1]["likes"] == "야구"
    assert cards[2]["name"] == "번역 없는 캐릭터"
