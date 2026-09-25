"""공개 캐릭터 자산 라우트 (/actions, /call-clips, /chapters).

자산 등록은 백오피스(별도 앱)로 넘어갔으므로, 여기서는 admin API 대신
서비스 함수·ORM 으로 직접 시딩해 공개 조회 쪽 계약만 검증한다.
"""

import uuid

from app.models.character.character import Character
from app.models.character.character_stage import CharacterStage
from app.services.character import action as action_service
from app.services.character import clip as clip_service


async def _seed_character(db, cid=1, *, is_active=False):
    db.add(Character(id=cid, name="Minji", is_active=is_active))
    await db.flush()
    return cid


async def _seed_action(db, cid, label, **kw):
    return await action_service.create_action(
        db, character_id=cid, key=f"api-svc/characters/{cid}/actions/{label}/original",
        size=10, is_video=True, label=label,
        icon=kw.get("icon"), description=kw.get("description"),
        sort_order=kw.get("sort_order"),
        access_tier=kw.get("access_tier", "free"),
        audience_rating=kw.get("audience_rating", "ALL"),
        action_category=kw.get("action_category"),
    )


async def _seed_clip(db, cid, clip_key, *, play_type=None, slots=None, **kw):
    if slots is None and play_type is not None:
        slots = [{"play_type": play_type, **({"label": kw.pop("label")} if "label" in kw else {})}]
    from sqlalchemy import select
    stage_no = kw.get("stage", 1)
    if await db.scalar(select(CharacterStage.id).where(CharacterStage.character_id == cid, CharacterStage.stage_no == stage_no)) is None:
        db.add(CharacterStage(character_id=cid, stage_no=stage_no, mode="FREE_CHAT" if stage_no == 4 else "MISSION", entry_relationship_stage="STRANGER", turn_limit=None if stage_no == 4 else 10))
        await db.flush()
    return await clip_service.register_clip(
        db, character_id=cid, clip_key=clip_key,
        key=f"api-svc/characters/{cid}/calls/{clip_key}/original",
        size=10, is_video=True, slots=slots, **kw,
    )


async def test_public_actions_list_active_ordered(client, db):
    cid = await _seed_character(db)
    await _seed_action(db, cid, "머리 쓰다듬기", icon="hand.wave", sort_order=0)
    await _seed_action(db, cid, "하트 뿅")  # sort_order 자동 append

    r = await client.get(f"/api/v1/characters/{cid}/actions")
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 2
    assert [a["label"] for a in body["actions"]] == ["머리 쓰다듬기", "하트 뿅"]
    assert body["actions"][0]["icon"] == "hand.wave"
    assert body["actions"][1]["sort_order"] == 1


async def test_public_legacy_actions_expose_content_flags(client, db):
    cid = await _seed_character(db)
    await _seed_action(
        db,
        cid,
        "다리 벌려 앉기",
        access_tier="paid",
        audience_rating="ADULT",
        action_category="private",
    )

    response = await client.get(f"/api/v1/characters/{cid}/actions")

    assert response.status_code == 200
    action = response.json()["actions"][0]
    assert action["access_tier"] == "paid"
    assert action["audience_rating"] == "ADULT"
    assert action["action_category"] == "private"


async def test_public_actions_404_for_missing_character(client, db):
    r = await client.get("/api/v1/characters/999/actions")
    assert r.status_code == 404


async def test_call_clips_groups_by_role_and_hides_draft(client, db):
    """통화 조회는 live만 보여주고 재생 역할별로 묶는다. idle은 무드 풀이다."""
    cid = await _seed_character(db)
    await _seed_clip(db, cid, "touch_hair", play_type="idle", mood="good", status="live")
    await _seed_clip(db, cid, "hair_flip", play_type="idle", mood="bad", status="live")
    await _seed_clip(
        db, cid, "surprised", play_type="reaction", mood="good",
        triggers=["unexpected_input"], status="live",
    )
    await _seed_clip(db, cid, "cheek_poke", play_type="followup", mood="good", status="live")
    await _seed_clip(db, cid, "not_ready", play_type="followup", mood="good")  # draft
    await _seed_clip(
        db, cid, "finger_heart", status="live", mood="good",
        slots=[
            {"play_type": "followup"},
            {"play_type": "action", "label": "하트 뿅", "icon": "heart.fill", "sort_order": 0},
        ],
    )

    data = (await client.get(f"/api/v1/characters/{cid}/call-clips")).json()
    assert sorted(data["idle"]) == ["bad", "good"]
    assert [c["clip_key"] for c in data["idle"]["good"]] == ["touch_hair"]
    assert data["reaction"][0]["triggers"] == ["unexpected_input"]
    # draft(not_ready)는 빠지고, 한 클립이 followup·action 양쪽에 배치될 수 있다
    assert sorted(c["clip_key"] for c in data["followup"]) == ["cheek_poke", "finger_heart"]
    assert data["action"][0]["label"] == "하트 뿅"


async def test_special_clips_expose_paid_and_adult_content_flags(client, db):
    """특별행동은 클립별 유료·성인 표시를 응답한다."""
    cid = await _seed_character(db)
    await _seed_clip(
        db,
        cid,
        "aegyo_bbuing",
        play_type="followup",
        title="뽅뽅 애교",
        status="live",
        access_tier="paid",
        audience_rating="ADULT",
        action_category="aegyo",
    )

    response = await client.get(f"/api/v1/characters/{cid}/special-clips?stage=1")

    assert response.status_code == 200
    action = response.json()["actions"][0]
    assert action["label"] == "뽅뽅 애교"
    assert action["asset_id"] == "aegyo_bbuing"
    assert action["access_tier"] == "paid"
    assert action["audience_rating"] == "ADULT"
    assert action["action_category"] == "aegyo"
    assert action["category"] == "aegyo"
    assert action["clip_key"] == "aegyo_bbuing"


async def test_special_clips_include_stage_independent_legacy_actions(client, db):
    # The public clip service keeps a short-lived per-character cache. Use a
    # dedicated id so this assertion cannot observe a previous test's clips.
    cid = await _seed_character(db, cid=88)
    await _seed_action(
        db,
        cid,
        "끈 내리기",
        access_tier="paid",
        audience_rating="ADULT",
        action_category="private",
    )

    response = await client.get(f"/api/v1/characters/{cid}/special-clips?stage=1")

    assert response.status_code == 200
    action = response.json()["actions"][0]
    assert action["id"] < 0
    assert action["label"] == "끈 내리기"
    assert action["category"] == "private"
    assert action["access_tier"] == "paid"
    assert action["audience_rating"] == "ADULT"


async def test_call_clips_404_for_unknown_character(client, db):
    assert (await client.get("/api/v1/characters/404/call-clips")).status_code == 404


async def test_call_clips_cache_respects_ttl(db, monkeypatch):
    """백오피스가 별도 프로세스라 명시적 무효화가 닿지 않는다 — TTL 로 갱신돼야 한다."""
    cid = await _seed_character(db, cid=77)
    await _seed_clip(db, cid, "first", play_type="followup", mood="good", status="live")

    before = await clip_service.call_clips(db, cid)
    assert [c["clip_key"] for c in before["followup"]] == ["first"]

    # register_clip 은 같은 프로세스 캐시를 비우므로, 다른 프로세스에서 올라온 상황을
    # 흉내내려면 등록 후 캐시를 원래 항목으로 되돌려 둔다.
    snapshot = dict(clip_service._CALL_CLIPS_CACHE)
    await _seed_clip(db, cid, "second", play_type="followup", mood="good", status="live")
    clip_service._CALL_CLIPS_CACHE.clear()
    clip_service._CALL_CLIPS_CACHE.update(snapshot)

    # TTL 이내에는 캐시가 그대로다
    cached = await clip_service.call_clips(db, cid)
    assert [c["clip_key"] for c in cached["followup"]] == ["first"]

    # TTL 이 지나면 다시 읽어 새 클립이 보인다
    monkeypatch.setattr(clip_service, "_CALL_CLIPS_TTL_SECONDS", 0.0)
    after = await clip_service.call_clips(db, cid)
    assert sorted(c["clip_key"] for c in after["followup"]) == ["first", "second"]


async def test_public_chapters_include_stage_uid_but_profile_does_not(client, db):
    cid = await _seed_character(db, is_active=True)
    stage_uid = uuid.uuid4()
    free_chat_uid = uuid.uuid4()
    db.add_all([
        CharacterStage(character_id=cid, stage_uid=stage_uid, mode="MISSION", entry_relationship_stage="STRANGER", stage_slug="CHAPTER_1", title="1장", goal="1장의 목표", turn_limit=15, stage_no=1),
        CharacterStage(character_id=cid, stage_uid=free_chat_uid, mode="FREE_CHAT", entry_relationship_stage="DATING", stage_slug="character-video-call", title="영상통화", goal="자유롭게 통화한다", turn_limit=None, stage_no=4),
    ])
    await db.flush()

    chapters = await client.get(f"/api/v1/characters/{cid}/chapters")
    assert chapters.status_code == 200
    assert chapters.json()["chapters"][0] == {
        "number": 1,
        "chapterUid": str(stage_uid),
        "chapterSlug": "CHAPTER_1",
        "title": "1장",
        "goal": "1장의 목표",
        "turnLimit": 15,
        "mode": "CHAPTER",
        "entryStage": "STRANGER",
    }
    assert chapters.json()["chapters"][1] == {
        "number": 4,
        "chapterUid": str(free_chat_uid),
        "chapterSlug": "character-video-call",
        "title": "영상통화",
        "goal": "자유롭게 통화한다",
        "turnLimit": None,
        "mode": "FREE_CHAT",
        "entryStage": "DATING",
    }

    profile = await client.get(f"/api/v1/characters/{cid}")
    assert profile.status_code == 200
    assert "characterUid" not in profile.json()


async def test_inactive_character_stages_are_404(client, db):
    cid = await _seed_character(db, is_active=False)
    db.add(CharacterStage(character_id=cid, mode="MISSION", entry_relationship_stage="STRANGER", title="1장", turn_limit=15, stage_no=1))
    await db.flush()

    r = await client.get(f"/api/v1/characters/{cid}/chapters")
    assert r.status_code == 404
