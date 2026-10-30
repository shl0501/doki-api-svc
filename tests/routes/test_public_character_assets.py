"""공개 캐릭터 자산 라우트 (/actions, /call-clips, /chapters).

자산 등록은 백오피스(별도 앱)로 넘어갔으므로, 여기서는 admin API 대신
서비스 함수·ORM 으로 직접 시딩해 공개 조회 쪽 계약만 검증한다.
"""

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import select

from app.config import get_settings
from app.models.character.character import Character
from app.models.character.character_stage import CharacterStage
from app.models.credit.special_clip_entitlement import MemberSpecialClipEntitlement
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.models.member.member_identity import MemberIdentity
from app.services.character import action as action_service
from app.services.character import clip as clip_service
from app.services.auth import create_access_token
from app.services.credit.ledger import grant_credits


#: 성인 클립 상거래는 웹 전용이다 — 인증 축을 검증하는 요청은 웹 표식을 싣는다.
WEB = {"X-Client-Platform": "web"}


def _auth(member_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(member_id)}"}


async def _girlfriend(db, member_id: int, cid: int) -> None:
    """특별행동은 여자친구에게만 열린다(2026-10-21). 관계 단계를 여자친구(3)로 둔다."""
    db.add(MemberCharacter(member_id=member_id, character_id=cid, cleared_stage_count=3))
    await db.flush()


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

    response = await client.get(f"/api/v1/characters/{cid}/actions", headers=WEB)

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

    response = await client.get(f"/api/v1/characters/{cid}/special-clips?stage=1", headers=WEB)

    assert response.status_code == 200
    action = response.json()["actions"][0]
    assert action["label"] == "뽅뽅 애교"
    assert action["clip_key"] == "aegyo_bbuing"
    # 저장 위치에서 온 값은 싣지 않는다.
    assert action["asset_id"] is None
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

    response = await client.get(f"/api/v1/characters/{cid}/special-clips?stage=1", headers=WEB)

    assert response.status_code == 200
    action = response.json()["actions"][0]
    assert action["id"] < 0
    assert action["label"] == "끈 내리기"
    assert action["category"] == "private"
    assert action["access_tier"] == "paid"
    assert action["audience_rating"] == "ADULT"


async def test_paid_adult_special_clip_hides_url_until_verified_purchase(client, db):
    cid = await _seed_character(db, cid=89)
    paid = await _seed_action(
        db,
        cid,
        "끈 내리기",
        access_tier="paid",
        audience_rating="ADULT",
        action_category="private",
    )
    db.add(Member(id=301, status="active"))
    db.add(
        MemberIdentity(
            member_id=301,
            identity_verification_id="iv-special-clip-adult",
            birth_date=date(1995, 1, 1),
            verified_at=datetime.now(timezone.utc),
        )
    )
    await db.flush()
    await _girlfriend(db, 301, cid)
    await grant_credits(db, member_id=301, paid=20, bonus=0)
    await db.commit()

    # 비로그인은 여자친구가 아니다 — 시트 전체가 잠기고 가격도 보내지 않는다.
    anonymous = (
        await client.get(f"/api/v1/characters/{cid}/special-clips?stage=1", headers=WEB)
    ).json()["actions"][0]
    assert anonymous["url"] is None
    assert anonymous["locked"] is True
    assert anonymous["lock_reason"] == "girlfriend_required"
    assert anonymous["credit_price"] is None

    adult = (
        await client.get(
            f"/api/v1/characters/{cid}/special-clips?stage=1", headers=_auth(301) | WEB
        )
    ).json()["actions"][0]
    assert adult["url"] is None
    assert adult["lock_reason"] == "purchase_required"
    assert adult["credit_price"] == 10
    assert adult["asset_ref"] == f"action:{paid.id}"

    headers = {**_auth(301), **WEB, "Idempotency-Key": "special-action-301"}
    purchased = await client.post(
        f"/api/v1/characters/{cid}/special-clips/action:{paid.id}/purchase",
        headers=headers,
        json={"expected_credit_price": 10},
    )
    assert purchased.status_code == 200
    assert purchased.json()["balance"] == 10
    assert purchased.json()["url"].endswith("actions/끈 내리기/original")

    replay = await client.post(
        f"/api/v1/characters/{cid}/special-clips/action:{paid.id}/purchase",
        headers=headers,
        json={"expected_credit_price": 10},
    )
    assert replay.status_code == 200
    assert replay.json()["already_purchased"] is True
    assert replay.json()["balance"] == 10
    assert len(list(await db.scalars(select(MemberSpecialClipEntitlement)))) == 1

    unlocked = (
        await client.get(
            f"/api/v1/characters/{cid}/special-clips?stage=1", headers=_auth(301) | WEB
        )
    ).json()["actions"][0]
    assert unlocked["locked"] is False
    assert unlocked["owned"] is True
    assert unlocked["url"].endswith("actions/끈 내리기/original")


async def test_paid_adult_special_clip_rejects_unverified_before_spending(client, db):
    cid = await _seed_character(db, cid=90)
    paid = await _seed_action(
        db,
        cid,
        "다리 벌려 앉기",
        access_tier="paid",
        audience_rating="ADULT",
        action_category="private",
    )
    db.add(Member(id=302, status="active"))
    await db.flush()
    await _girlfriend(db, 302, cid)
    await grant_credits(db, member_id=302, paid=20, bonus=0)
    await db.commit()

    response = await client.post(
        f"/api/v1/characters/{cid}/special-clips/action:{paid.id}/purchase",
        headers={**_auth(302), **WEB, "Idempotency-Key": "special-action-302"},
        json={"expected_credit_price": 10},
    )

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "IDENTITY_VERIFICATION_REQUIRED"
    assert list(await db.scalars(select(MemberSpecialClipEntitlement))) == []


async def test_paid_character_clip_can_be_purchased_and_unlocked(client, db):
    cid = await _seed_character(db, cid=92)
    # 사는 것은 private 탭뿐이다(2026-10-21).
    clip = await _seed_clip(
        db,
        cid,
        "paid_private",
        play_type="action",
        label="유료 스페셜",
        title="유료 스페셜",
        status="live",
        access_tier="paid",
        audience_rating="ALL",
        action_category="private",
    )
    db.add(Member(id=303, status="active"))
    await db.flush()
    await _girlfriend(db, 303, cid)
    await grant_credits(db, member_id=303, paid=0, bonus=10)
    await db.commit()

    response = await client.post(
        f"/api/v1/characters/{cid}/special-clips/clip:{clip.id}/purchase",
        headers={**_auth(303), "Idempotency-Key": "special-clip-303"},
        json={"expected_credit_price": 10},
    )

    assert response.status_code == 200
    assert response.json()["spent_free_credit"] == 10
    assert response.json()["balance"] == 0
    entitlement = await db.scalar(select(MemberSpecialClipEntitlement))
    assert entitlement.character_clip_id == clip.id
    assert entitlement.character_action_id is None


async def test_protected_clip_does_not_leak_through_call_clips(client, db):
    cid = await _seed_character(db, cid=91)
    await _seed_clip(
        db,
        cid,
        "private_pose",
        play_type="followup",
        title="프라이빗 포즈",
        status="live",
        access_tier="paid",
        audience_rating="ADULT",
        action_category="private",
    )

    response = await client.get(f"/api/v1/characters/{cid}/call-clips?stage=1")

    assert response.status_code == 200
    assert response.json()["followup"] == []


async def test_private_clip_does_not_leak_through_call_clips_even_if_free(client, db):
    """private 는 여자친구여도 한 편씩 사는 탭이다. 등급(access_tier)이 free 로 남아 있어도
    자동 묶음으로 URL 이 나가면 사지 않고 본다. private 가 아닌 무료 특별행동은 그대로 나간다."""
    cid = await _seed_character(db, cid=92)
    await _seed_clip(
        db, cid, "private_pose", play_type="followup", status="live",
        access_tier="free", audience_rating="ALL", action_category="private",
    )
    await _seed_clip(
        db, cid, "aegyo_bbuing", play_type="followup", status="live",
        access_tier="free", audience_rating="ALL", action_category="aegyo",
    )

    response = await client.get(f"/api/v1/characters/{cid}/call-clips?stage=1")

    assert response.status_code == 200
    assert [c["clip_key"] for c in response.json()["followup"]] == ["aegyo_bbuing"]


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
    monkeypatch.setattr(get_settings(), "call_clips_cache_seconds", 0.0)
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
    db.add(CharacterStage(character_id=cid, mode="MISSION", entry_relationship_stage="STRANGER", title="1장", goal="1장의 목표", turn_limit=15, stage_no=1))
    await db.flush()

    r = await client.get(f"/api/v1/characters/{cid}/chapters")
    assert r.status_code == 404

    web = await client.get(f"/api/v1/characters/{cid}/chapters", headers=WEB)
    assert web.status_code == 200
    assert web.json()["chapters"][0]["title"] == "1장"


async def test_special_clip_is_not_sold_when_the_price_row_is_missing(client, db):
    """가격의 출처는 DB 하나다. 행이 사라졌을 때 코드가 값을 지어내 계속 받으면 안 된다."""
    from tests.app_settings_seed import delete_app_setting

    cid = await _seed_character(db, cid=93)
    clip = await _seed_clip(
        db,
        cid,
        "paid_private",
        play_type="action",
        label="유료 스페셜",
        title="유료 스페셜",
        status="live",
        access_tier="paid",
        audience_rating="ALL",
        action_category="private",
    )
    db.add(Member(id=304, status="active"))
    await db.flush()
    await _girlfriend(db, 304, cid)
    await grant_credits(db, member_id=304, paid=0, bonus=10)
    await delete_app_setting(db, "price.private_action_cost")
    await db.commit()

    response = await client.post(
        f"/api/v1/characters/{cid}/special-clips/clip:{clip.id}/purchase",
        headers={**_auth(304), "Idempotency-Key": "special-clip-304"},
        json={"expected_credit_price": 10},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "SPECIAL_CLIP_PRICE_UNAVAILABLE"
    assert await db.scalar(select(MemberSpecialClipEntitlement)) is None


async def test_special_clips_fall_back_to_lower_stage_with_special_actions(client, db):
    """요청 단계에 감정 클립만 있으면 특별행동이 있는 아래 단계를 준다(이하은 3단계 빈 시트)."""
    from tests.app_settings_seed import set_app_setting

    await set_app_setting(db, "stage.min_clips", "1")
    cid = await _seed_character(db, cid=91)
    await _seed_clip(db, cid, "aegyo_bbuing", play_type="followup", title="뽅뽅", status="live", stage=2)
    await _seed_clip(db, cid, "smile", play_type="reaction", status="live", stage=3)
    # 3단계를 요청할 수 있으려면 그 단계가 열려 있어야 한다.
    db.add(Member(id=9101, status="active"))
    await db.flush()
    await _girlfriend(db, 9101, cid)
    headers = {**WEB, **_auth(9101)}

    body = (await client.get(f"/api/v1/characters/{cid}/special-clips?stage=3", headers=headers)).json()
    assert [a["clip_key"] for a in body["actions"]] == ["aegyo_bbuing"]

    # 올라가지는 않는다 — 1단계를 요청하면 2단계 행동을 미리 보여 주지 않는다.
    body = (await client.get(f"/api/v1/characters/{cid}/special-clips?stage=1", headers=headers)).json()
    assert body["actions"] == []


def test_storage_action_category_maps_tab_ids_to_db_values():
    from app.services.character.action_category import storage_action_category

    assert storage_action_category("allure") == "sexy"
    assert storage_action_category(" Sexy ") == "sexy"
    assert storage_action_category("interaction") == "touch"
    assert storage_action_category("cute") == "aegyo"
    assert storage_action_category("private") == "private"


async def _stub_followup_picker(monkeypatch) -> list[int]:
    """후속 클립 선택의 바깥 LLM 호출을 막고, 불린 횟수를 센다."""
    from app.api.routes import characters as character_routes

    calls: list[int] = []

    async def _pick(pool, **_kw):
        calls.append(len(pool))
        return None

    monkeypatch.setattr(character_routes, "pick_clip", _pick)
    return calls


async def test_followup_clip_requires_login_before_calling_the_model(client, db, monkeypatch):
    """후속 클립은 턴마다 바깥 LLM 을 부른다. 토큰 없는 요청은 모델에 닿기 전에 401 이다."""
    calls = await _stub_followup_picker(monkeypatch)
    cid = await _seed_character(db, cid=93)
    await _seed_clip(db, cid, "smile", play_type="reaction", status="live")

    response = await client.post(
        f"/api/v1/characters/{cid}/followup-clip", json={"reply_text": "안녕", "stage": 1}
    )

    assert response.status_code == 401
    assert calls == []


async def test_followup_clip_rejects_stage_above_max_without_growing_cache(client, db, monkeypatch):
    """단계는 1~4 뿐이다. 그 밖의 값마다 클립 캐시 항목이 새로 생기면 안 된다."""
    calls = await _stub_followup_picker(monkeypatch)
    cid = await _seed_character(db, cid=94)
    await _seed_clip(db, cid, "smile", play_type="reaction", status="live")
    db.add(Member(id=9401, status="active"))
    await db.flush()
    clip_service.invalidate_call_clips()

    over = await client.post(
        f"/api/v1/characters/{cid}/followup-clip",
        json={"reply_text": "안녕", "stage": 5},
        headers=_auth(9401),
    )
    assert over.status_code == 422
    assert len(clip_service._CALL_CLIPS_CACHE) == 0

    ok = await client.post(
        f"/api/v1/characters/{cid}/followup-clip",
        json={"reply_text": "안녕", "stage": 4},
        headers=_auth(9401),
    )
    assert ok.status_code == 200
    assert ok.json()["kind"] == "none"
    assert calls == [1]


async def _seed_stage_sets(db, cid: int) -> None:
    """1~3 관계 단계와 4 특전 단계에 한 편씩. 단계마다 감정 클립 하나, 특별행동 하나."""
    from tests.app_settings_seed import set_app_setting

    await set_app_setting(db, "stage.min_clips", "1")
    for stage in (1, 2, 3, 4):
        await _seed_clip(db, cid, f"s{stage}__smile", play_type="reaction", status="live", stage=stage)
        await _seed_clip(
            db, cid, f"s{stage}__aegyo_bbuing", play_type="followup", status="live", stage=stage
        )


async def test_call_clips_do_not_open_a_stage_the_viewer_has_not_reached(client, db):
    """단계는 화면이 고르지만, 아직 못 연 단계의 세트(옷·장소)는 주지 않는다(ADR-0016 §3)."""
    cid = await _seed_character(db, cid=95)
    await _seed_stage_sets(db, cid)
    db.add(Member(id=9501, status="active"))
    db.add(Member(id=9502, status="active"))
    db.add(MemberCharacter(member_id=9501, character_id=cid, cleared_stage_count=1))
    await db.flush()
    await _girlfriend(db, 9502, cid)
    clip_service.invalidate_call_clips()

    async def served_stage(stage: int, headers: dict | None = None) -> int:
        response = await client.get(
            f"/api/v1/characters/{cid}/call-clips?stage={stage}", headers=headers or {}
        )
        assert response.status_code == 200
        return response.json()["stage"]

    # 비로그인은 첫 단계만.
    assert await served_stage(3) == 1
    # 1단계를 깬 회원은 2단계까지. 특전은 관계 단계를 다 깬 뒤에.
    assert await served_stage(3, _auth(9501)) == 2
    assert await served_stage(4, _auth(9501)) == 2
    assert await served_stage(1, _auth(9501)) == 1
    # 여자친구는 특전까지.
    assert await served_stage(4, _auth(9502)) == 4


async def test_special_clips_do_not_open_a_stage_the_viewer_has_not_reached(client, db):
    cid = await _seed_character(db, cid=96)
    await _seed_stage_sets(db, cid)

    body = (await client.get(f"/api/v1/characters/{cid}/special-clips?stage=3", headers=WEB)).json()

    assert [a["clip_key"] for a in body["actions"] if a["id"] > 0] == ["s1__aegyo_bbuing"]


async def test_followup_clip_picks_from_a_stage_the_viewer_has_reached(client, db, monkeypatch):
    from app.api.routes import characters as character_routes

    pools: list[list[str]] = []

    async def _pick(pool, **_kw):
        pools.append(sorted(c["clip_key"] for c in pool))
        return None

    monkeypatch.setattr(character_routes, "pick_clip", _pick)
    cid = await _seed_character(db, cid=97)
    await _seed_stage_sets(db, cid)
    db.add(Member(id=9701, status="active"))
    await db.flush()
    clip_service.invalidate_call_clips()

    response = await client.post(
        f"/api/v1/characters/{cid}/followup-clip",
        json={"reply_text": "안녕", "stage": 3},
        headers=_auth(9701),
    )

    assert response.status_code == 200
    assert pools == [["s1__smile"]]
