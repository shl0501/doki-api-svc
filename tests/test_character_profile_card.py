"""프로필 카드 — 새 신상 항목, 단계별로 열리는 TMI, 언어별 번역과 한국어 폴백."""

import json

import pytest
from sqlalchemy import select

from app.models.character.character import Character
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.member.member import Member
from app.services.auth import create_access_token
from scripts.load_stage_intro_panels import (
    CARD_FIELDS,
    CORE_PROFILE_UPDATES,
    apply_profile_cards,
    load_profile_cards,
)

TMI = [
    {"text": "처음부터 보이는 이야기", "reveal_stage": 0},
    {"text": "첫 단계를 깨면 열리는 이야기", "reveal_stage": 1},
    {"text": "여자친구가 되면 열리는 이야기", "reveal_stage": 3},
]


async def _character(db, **overrides) -> Character:
    character = Character(
        id=2, name="이서연", handle="lee-seoyeon", job="대학생", hobby="산책", likes="흐린 날",
        tmi="티켓을 모은다", description="사진을 전공한다", is_active=True, **overrides,
    )
    db.add(character)
    await db.flush()
    return character


async def test_profile_without_a_card_keeps_the_old_shape(client, db):
    await _character(db)
    body = (await client.get("/api/v1/characters/2")).json()
    assert body["tmi"] == "티켓을 모은다"
    assert body["mbti"] is None
    assert body["tmi_items"] == []
    assert body["content_locale"] == "ko"


@pytest.mark.parametrize("preferred_locale, locale, name", [
    ("ko-KR", "ko", "이서연"), ("en-US", "en", "Lee Seoyeon"),
    ("ja-JP", "ja", "イ・ソヨン"), ("hi-IN", "hi", "ली सोयोन"),
])
async def test_profile_uses_unified_account_selection(client, db, preferred_locale, locale, name):
    await _character(db)
    db.add(Member(id=1, status="active", preferred_locale=preferred_locale))
    db.add(CharacterProfileCard(character_id=2, locale=locale, name=name))
    await db.flush()
    headers = {"Authorization": f"Bearer {create_access_token(1)}"}

    response = await client.get("/api/v1/characters/2", headers=headers)

    assert response.status_code == 200
    assert response.json()["content_locale"] == locale
    assert response.json()["name"] == name


async def test_profile_query_overrides_account_without_saving_and_keeps_translation_fallback(client, db):
    await _character(db)
    member = Member(id=1, status="guest", preferred_locale="hi-IN")
    db.add(member)
    db.add(CharacterProfileCard(character_id=2, locale="ko", mbti="ISFP"))
    db.add(CharacterProfileCard(character_id=2, locale="hi", name="ली सोयोन"))
    db.add(CharacterProfileCard(character_id=2, locale="ja", name="イ・ソヨン"))
    await db.flush()
    headers = {"Authorization": f"Bearer {create_access_token(1)}"}

    japanese = await client.get("/api/v1/characters/2", headers=headers, params={"locale": "ja"})
    assert japanese.status_code == 200
    assert japanese.json()["content_locale"] == "ja"
    assert japanese.json()["name"] == "イ・ソヨン"
    assert japanese.json()["mbti"] == "ISFP"
    await db.refresh(member)
    assert member.preferred_locale == "hi-IN"
    hindi = await client.get("/api/v1/characters/2", headers=headers)
    assert hindi.json()["content_locale"] == "hi"
    assert hindi.json()["name"] == "ली सोयोन"


@pytest.mark.parametrize("member_id", [None, 999])
async def test_public_profile_without_member_uses_korean(client, db, member_id):
    await _character(db)
    headers = {} if member_id is None else {"Authorization": f"Bearer {create_access_token(member_id)}"}
    response = await client.get("/api/v1/characters/2", headers=headers)
    assert response.status_code == 200
    assert response.json()["content_locale"] == "ko"


async def test_explicit_content_query_does_not_read_account_settings():
    from app.api.content_locale import resolve_content_locale

    class UnavailableAccountDatabase:
        async def scalar(self, *args, **kwargs):
            raise AssertionError("explicit query must not read account settings")

        async def execute(self, *args, **kwargs):
            raise AssertionError("explicit query must not read account settings")

    assert await resolve_content_locale(UnavailableAccountDatabase(), "ja", 1) == "ja"


async def test_card_fields_and_locked_tmi_for_a_newcomer(client, db):
    await _character(db)
    db.add(CharacterProfileCard(
        character_id=2, locale="ko", mbti="ISFP", favorite_foods="리조토, 케이크",
        favorite_drink="아메리카노", dislikes="재촉", ideal_date="사진 산책",
        everyday_habit="필름 케이스에 메모", tmi_items=TMI,
    ))
    await db.flush()
    body = (await client.get("/api/v1/characters/2")).json()
    assert body["mbti"] == "ISFP"
    assert body["favorite_foods"] == "리조토, 케이크"
    assert body["ideal_date"] == "사진 산책"
    # 기존 항목의 정본은 계속 character 다.
    assert body["description"] == "사진을 전공한다"
    items = body["tmi_items"]
    assert [i["locked"] for i in items] == [False, True, True]
    assert items[0]["text"] == "처음부터 보이는 이야기"
    # 잠긴 줄은 문장이 내려가지 않는다.
    assert items[1]["text"] is None and items[2]["text"] is None
    assert [i["reveal_stage"] for i in items] == [0, 1, 3]


@pytest.mark.parametrize("locale, name, description, drink, tmi", [
    ("ja", "イ・ソヨン", "写真を専攻している", "ホットアメリカーノ", "最初から見える話"),
    ("hi", "ली सोयोन", "फ़ोटोग्राफ़ी की छात्रा", "गरम कॉफ़ी", "पहली कहानी"),
])
async def test_translated_card_overrides_field_by_field(client, db, locale, name, description, drink, tmi):
    await _character(db)
    db.add(CharacterProfileCard(character_id=2, locale="ko", mbti="ISFP", favorite_drink="아메리카노", tmi_items=TMI))
    db.add(CharacterProfileCard(
        character_id=2, locale=locale, name=name, description=description,
        favorite_drink=drink,
        tmi_items=[{"text": tmi, "reveal_stage": 0}],
    ))
    await db.flush()
    body = (await client.get("/api/v1/characters/2", params={"locale": locale})).json()
    assert body["content_locale"] == locale
    assert body["name"] == name
    assert body["description"] == description
    assert body["favorite_drink"] == drink
    assert body["tmi_items"] == [{"text": tmi, "reveal_stage": 0, "locked": False}]
    # 번역이 없는 칸은 한국어 값으로 떨어진다.
    assert body["mbti"] == "ISFP"
    assert body["job"] == "대학생"

    english = (await client.get("/api/v1/characters/2", params={"locale": "en"})).json()
    assert english["name"] == "이서연"
    assert english["favorite_drink"] == "아메리카노"


def test_bundle_covers_the_ten_characters_with_staged_tmi():
    cards = load_profile_cards()
    assert {c["character_handle"] for c in cards} == {
        "lee-seoyeon", "park-sera", "lee-haeun", "han-somin", "seo-jian", "yoon-chaerin",
        "kang-harin", "han-jiwoo", "yoon-seorin", "jung-daon",
        "seo-doha", "baek-ijun", "kwon-taeyun", "yoon-chaei", "cha-yugeon",
    }
    for card in cards:
        stages = [i["reveal_stage"] for i in card["tmi_items"]]
        if card["character_handle"] in {"yoon-seorin", "jung-daon"}:
            assert stages == sorted(stages) and set(stages) == {0, 1, 2, 3}
        else:
            assert stages == [0, 1, 2, 3]
        assert len(card["mbti"]) == 4
        for name in ("favorite_foods", "favorite_drink", "dislikes", "ideal_date", "everyday_habit"):
            assert card[name]
            limit = CharacterProfileCard.__table__.c[name].type.length
            assert len(card[name]) <= limit, (card["character_handle"], name)


@pytest.mark.parametrize("patch, message", [
    ({"locale": "fr"}, "unsupported locale"),
    ({"nickname": "오타"}, "unknown profile card fields"),
    ({"tmi_items": [{"text": "x", "reveal_stage": 9}]}, "reveal_stage"),
    ({"tmi_items": [{"text": " ", "reveal_stage": 1}]}, "tmi item"),
    ({"tags": ["하나", "둘", "셋", "넷", "다섯"]}, "at most 4 tags"),
    ({"tags": ["#다정함"]}, "without '#'"),
    ({"tags": ["열세글자가넘는아주긴해시태그"]}, "1..12 chars"),
    ({"tags": [" "]}, "non-empty"),
    ({"tags": [3]}, "non-empty strings"),
    ({"tags": "다정함"}, "must be a list"),
    ({"tags": ["다정함", "다정함"]}, "duplicate"),
])
def test_bad_bundle_is_rejected_before_anything_is_written(tmp_path, patch, message):
    card = {"character_handle": "lee-seoyeon", "mbti": "ISFP", **patch}
    path = tmp_path / "cards.json"
    path.write_text(json.dumps({"cards": [card]}))
    with pytest.raises(ValueError, match=message):
        load_profile_cards(path)


async def test_loader_replaces_cards_fills_empty_height_and_skips_missing_characters(db):
    await _character(db, height=None)
    cards = [
        {"character_handle": "lee-seoyeon", "height": "167cm", "mbti": "ISFP", "tmi_items": TMI},
        {"character_handle": "nobody", "mbti": "ENFP"},
    ]
    for _ in range(2):  # 몇 번을 돌려도 한 줄이다
        applied = await db.run_sync(lambda session: apply_profile_cards(session.connection(), cards))
        assert applied == 1
    rows = (await db.scalars(select(CharacterProfileCard))).all()
    assert len(rows) == 1 and rows[0].mbti == "ISFP" and rows[0].tmi_items == TMI
    assert set(CARD_FIELDS) <= set(CharacterProfileCard.__table__.c.keys())
    character = await db.get(Character, 2)
    await db.refresh(character)
    assert character.height == "167cm"

    # 이미 키가 있으면 덮지 않는다.
    cards[0]["height"] = "999cm"
    await db.run_sync(lambda session: apply_profile_cards(session.connection(), cards))
    await db.refresh(character)
    assert character.height == "167cm"


async def test_loader_accepts_and_persists_hindi_cards(db, tmp_path):
    await _character(db)
    path = tmp_path / "cards.json"
    path.write_text(json.dumps({"cards": [{
        "character_handle": "lee-seoyeon", "locale": "hi", "name": "ली सोयोन",
    }]}))
    cards = load_profile_cards(path)
    assert await db.run_sync(lambda session: apply_profile_cards(session.connection(), cards)) == 1
    row = await db.scalar(select(CharacterProfileCard))
    assert (row.locale, row.name) == ("hi", "ली सोयोन")


async def test_gym_reception_draft_profile_keeps_unearned_tmi_hidden(client, db):
    character = Character(
        name="한지우", handle="han-jiwoo", age="26", height="170cm", job="헬스장 인포 알바",
        is_active=False, call_enabled=False, chat_enabled=False,
    )
    db.add(character)
    await db.flush()
    card = next(c for c in load_profile_cards() if c["character_handle"] == "han-jiwoo")
    db.add(CharacterProfileCard(
        character_id=character.id, locale="ko",
        **{k: v for k, v in card.items() if k not in {"character_handle", "locale", "height"}},
    ))
    await db.flush()
    response = await client.get(f"/api/v1/characters/{character.id}", params={"locale": "ja"})
    assert response.status_code == 200
    body = response.json()
    assert (body["name"], body["job"], body["height"], body["mbti"]) == ("한지우", "헬스장 인포 알바", "170cm", "ENFJ")
    assert [item["locked"] for item in body["tmi_items"]] == [False, True, True, True]
    assert all(item["text"] is None for item in body["tmi_items"][1:])


def test_bundle_has_four_tags_per_card_in_every_locale():
    cards = load_profile_cards()
    by_handle: dict[str, set[str]] = {}
    for card in cards:
        tags = card["tags"]
        assert len(tags) == 4 and len(set(tags)) == 4, (card["character_handle"], card["locale"])
        assert all(0 < len(tag) <= 12 and "#" not in tag for tag in tags)
        by_handle.setdefault(card["character_handle"], set()).add(card["locale"])
    # 번역 카드가 아직 없는 캐릭터(윤서린)도 있다. 한국어 카드는 모두 있어야 하고, 있는 번역 카드는 모두 태그를 단다.
    assert all("ko" in locales and locales <= {"ko", "en", "ja", "hi", "es", "yue"} for locales in by_handle.values())


def test_seo_jian_profile_matches_the_actor_neighbor_story_in_every_locale():
    cards = [card for card in load_profile_cards() if card["character_handle"] == "seo-jian"]
    assert {card["locale"] for card in cards} == {"ko", "en", "ja", "hi", "es", "yue"}
    for card in cards:
        assert "304" in card["description"]
        assert len(card["tmi_items"]) == 4
        assert "stylist" not in str(card).lower()
    assert CORE_PROFILE_UPDATES["seo-jian"]["job"] == "배우 지망생"


async def test_loader_writes_tags_and_stays_idempotent(db):
    await _character(db)
    cards = [
        {"character_handle": "lee-seoyeon", "tags": ["다정함", "필름카메라"]},
        {"character_handle": "lee-seoyeon", "locale": "en", "tags": ["gentle"]},
    ]
    for _ in range(2):
        await db.run_sync(lambda session: apply_profile_cards(session.connection(), cards))
    rows = (await db.scalars(select(CharacterProfileCard).order_by(CharacterProfileCard.locale))).all()
    assert [(r.locale, r.tags) for r in rows] == [("en", ["gentle"]), ("ko", ["다정함", "필름카메라"])]


async def test_profile_tags_follow_locale_and_fall_back_to_korean(client, db):
    await _character(db)
    body = (await client.get("/api/v1/characters/2")).json()
    assert body["tags"] == []

    db.add(CharacterProfileCard(character_id=2, locale="ko", tags=["다정함", "필름카메라"]))
    db.add(CharacterProfileCard(character_id=2, locale="ja", tags=["癒し系"]))
    db.add(CharacterProfileCard(character_id=2, locale="en", name="Lee Seoyeon"))
    await db.flush()
    assert (await client.get("/api/v1/characters/2")).json()["tags"] == ["다정함", "필름카메라"]
    assert (await client.get("/api/v1/characters/2", params={"locale": "ja"})).json()["tags"] == ["癒し系"]
    # 영어 카드는 있지만 태그가 비어 있으면 한국어 카드 태그로 떨어진다.
    assert (await client.get("/api/v1/characters/2", params={"locale": "en"})).json()["tags"] == ["다정함", "필름카메라"]
