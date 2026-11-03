"""실제 배포 묶음의 힌디어가 적재·조회에서 한국어 폴백을 대체한다."""

import re

from sqlalchemy import select

from app.models import Character, CharacterProfileCard, CharacterStage
from scripts.load_interactive_stage_stories import load_document, prepare_rows, replace_rows
from scripts.load_stage_intro_panels import apply_profile_cards, load_profile_cards


HANDLES = (
    "lee-seoyeon", "park-sera", "lee-haeun", "han-somin", "seo-jian",
    "yoon-chaerin", "kang-harin",
)
HINDI_NAMES = (
    "ली सोयोन", "पाक सेरा", "ली हाएउन", "हान सोमिन", "सो जियान",
    "नाम ग्युरी", "कांग हारिन",
)
PROFILE_TEXT_FIELDS = (
    "name", "tagline", "description", "job", "hobby", "likes", "tmi",
    "favorite_foods", "favorite_drink", "dislikes", "ideal_date", "everyday_habit",
)


def _assert_hindi(text):
    assert text and re.search(r"[\u0900-\u097f]", text), text
    assert not re.search(r"[가-힣]", text), text


async def _characters(db):
    for id, handle in enumerate(HANDLES, 200):
        db.add(Character(
            id=id, handle=handle, name="한국어 이름", description="한국어 소개",
            job="한국어 직업", hobby="한국어 취미", likes="한국어 취향", tmi="한국어 이야기",
            tagline="한국어 한 줄 소개", is_active=True,
        ))
    await db.flush()


async def test_deploy_cards_give_all_seven_profiles_hindi_without_korean_fallback(client, db):
    await _characters(db)
    cards = load_profile_cards()
    for _ in range(2):
        await db.run_sync(lambda session: apply_profile_cards(session.connection(), cards))
    for id, name in enumerate(HINDI_NAMES, 200):
        response = await client.get(f"/api/v1/characters/{id}", params={"locale": "hi"})
        assert response.status_code == 200
        profile = response.json()
        assert profile["content_locale"] == "hi"
        assert profile["name"] == name
        for field in PROFILE_TEXT_FIELDS:
            _assert_hindi(profile[field])
        assert [item["locked"] for item in profile["tmi_items"]] == [False, True, True, True]
        _assert_hindi(profile["tmi_items"][0]["text"])
        assert all(item["text"] is None for item in profile["tmi_items"][1:])
    rows = list(await db.scalars(select(CharacterProfileCard)))
    assert len(rows) == 42  # 7명 × ko·hi·en·ja·es·yue. 재적재도 언어별 한 줄만 남긴다.


async def test_deploy_intros_serve_all_twenty_one_hindi_sets_with_original_media_and_identity(
    client, db, add_call_stage_catalog,
):
    await _characters(db)
    for id in range(200, 207):
        await add_call_stage_catalog(id, stages=(
            (1, "relationship", "알아가는 중"),
            (2, "relationship", "썸타는 중"),
            (3, "relationship", "여자친구"),
        ))
    before = (await db.execute(select(CharacterStage.id, CharacterStage.stage_uid))).all()
    document = load_document()
    # 이 회귀는 힌디어를 저작한 기존 7명만 검증한다. 새 한국어 초안은 별도 등록 테스트가 맡는다.
    document = {**document, "stages": [s for s in document["stages"] if s["character_handle"] in HANDLES]}
    prepared = await db.run_sync(lambda session: prepare_rows(session.connection(), document))
    for _ in range(2):
        await db.run_sync(lambda session: replace_rows(session.connection(), prepared))
    assert (await db.execute(select(CharacterStage.id, CharacterStage.stage_uid))).all() == before
    for id in range(200, 207):
        ko = (await client.get(f"/api/v1/characters/{id}")).json()
        response = await client.get(f"/api/v1/characters/{id}", params={"locale": "hi"})
        assert response.status_code == 200
        hi = response.json()
        assert len(hi["stages"]) == 3
        for original, translated in zip(ko["stages"], hi["stages"], strict=True):
            assert translated["index"] == original["index"]
            _assert_hindi(translated["label"])
            _assert_hindi(translated["story"])
            assert translated["intro"] == []
            for source, panel in zip(original["intro_panels"], translated["intro_panels"], strict=True):
                assert (panel["no"], panel["type"], panel["image"]) == (source["no"], source["type"], source["image"])
                _assert_hindi(panel["text"])
                if panel["presentation"]:
                    for field in ("title", "subtitle", "relationship", "place", "time", "ending_line"):
                        if field in source["presentation"]:
                            _assert_hindi(panel["presentation"][field])
                    assert panel["presentation"]["prologue_panel_nos"] == source["presentation"]["prologue_panel_nos"]
                if panel["choices"]:
                    for original_choice, choice in zip(source["choices"], panel["choices"], strict=True):
                        assert (choice["id"], choice["response_type"]) == (original_choice["id"], original_choice["response_type"])
                        _assert_hindi(choice["text"])
                        _assert_hindi(choice["response"])
                if panel["type"] == "ARRIVAL":
                    _assert_hindi(panel["label"])
                    _assert_hindi(panel["action_text"])


async def test_missing_foreign_stage_copy_does_not_expose_korean(client, db, add_call_stage_catalog):
    # 힌디어 저작본이 없는 캐릭터여야 한다 — 정다온은 2026-10-22 에 네 언어가 생겨 더는 예가 아니다.
    db.add(Character(id=250, handle="no-foreign-copy", name="번역 없는 캐릭터", is_active=True))
    await db.flush()
    await add_call_stage_catalog(250, stages=((1, "relationship", "알아가는 중"),))

    stage = (await client.get("/api/v1/characters/250", params={"locale": "hi"})).json()["stages"][0]
    _assert_hindi(stage["label"])
    assert stage["story"] is None
    assert stage["intro"] == []
    assert stage["intro_panels"] == []
