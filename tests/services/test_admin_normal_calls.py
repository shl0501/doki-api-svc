"""관리자 직통은 실제 FREE_CHAT이며 기존 회원·관계 진행·과금은 격리된다."""

import uuid

import pytest
from sqlalchemy import select

from app.models import Character, CharacterStage, Member, MemberCharacter, VideoChatting
from app.services.character import admin_calls, chat_svc, relationship
from app.services.conversation import service
from app.services.credit import call_billing
from tests.chat_clients import make_chat
from tests.routes.test_call_credit import _seed, _prices, _start, _balance

pytestmark = pytest.mark.asyncio


async def admin(db):
    member = await db.get(Member, 1)
    member.email = "owner@example.com"
    await db.commit()


async def test_admin_call_pins_free_chat_without_advancing_relationship(db, client):
    await _seed(db)
    await admin(db)
    response = await _start(client)
    assert response.status_code == 201, response.text
    call = await db.get(VideoChatting, response.json()["call_id"])
    chosen = await chat_svc.resolve_call_chapter(db, call)
    chapter = await db.get(CharacterStage, call.character_stage_id)
    assert chapter.mode == "FREE_CHAT" and chapter.turn_limit is None
    assert chosen.stage_uid == str(chapter.stage_uid)
    assert chosen.carryover_from_run_id is None
    assert await relationship.get_stage(db, member_id=1, character_id=1) == 0
    # 문자 채팅의 챕터 선택과 관계/특별행동 잠금은 이 변경에 포함하지 않는다.
    text_chapter = await chat_svc.resolve_next_chapter(db, 1, 1)
    assert text_chapter.stage_uid != chosen.stage_uid


async def test_new_character_needs_no_id_allowlist(db):
    await _seed(db)
    await admin(db)
    character = Character(id=20001, name="새 캐릭터", handle="new-admin-call")
    db.add(character)
    await db.flush()
    chapter = CharacterStage(
        character_id=character.id, stage_uid=uuid.uuid4(), stage_no=7,
        mode="FREE_CHAT", entry_relationship_stage="STRANGER", turn_limit=None,
    )
    db.add(chapter)
    await db.commit()
    result = await service.start_or_resume_call(make_chat(), db, member_id=1, character_id=character.id)
    assert result.call.character_stage_id == chapter.id
    assert await relationship.get_stage(db, member_id=1, character_id=character.id) == 0


@pytest.mark.parametrize("email,status", [("other@example.com", "active"), ("owner@example.com", "guest")])
async def test_non_admin_keeps_mission_entry(db, email, status):
    await _seed(db)
    member = await db.get(Member, 1)
    member.email, member.status = email, status
    await db.commit()
    result = await service.start_or_resume_call(make_chat(), db, member_id=1, character_id=1)
    assert result.call.character_stage_id is None
    chosen = await chat_svc.resolve_call_chapter(db, result.call)
    chapter = await db.scalar(select(CharacterStage).where(CharacterStage.stage_uid == uuid.UUID(chosen.stage_uid)))
    assert chapter.turn_limit == 10


async def test_existing_mission_is_closed_before_admin_free_call(db):
    await _seed(db)
    old = await service.start_or_resume_call(make_chat(), db, member_id=1, character_id=1)
    await db.commit()
    await admin(db)
    new = await service.start_or_resume_call(make_chat(), db, member_id=1, character_id=1)
    assert new.call.id != old.call.id and not new.resumed
    assert old.call.status == "ended" and old.call.mission_cleared is None
    assert new.call.character_stage_id is not None
    same = await service.start_or_resume_call(make_chat(), db, member_id=1, character_id=1)
    assert same.call.id == new.call.id
    assert await relationship.get_stage(db, member_id=1, character_id=1) == 0


async def test_bound_mission_waits_for_exact_run_cleanup(db, monkeypatch):
    from app.models import ChatRunFinalization
    from app.services.conversation import finalization_worker
    from app.services.conversation.errors import ChatSettlementUnavailable
    from tests.services.test_call_finalization import seed

    _, identity, old = await seed(db)
    member = await db.get(Member, identity.member_id)
    member.email = "owner@example.com"
    character = await db.get(Character, identity.character_id)
    character.chat_enabled = True
    db.add(CharacterStage(
        character_id=character.id, stage_uid=uuid.uuid4(), stage_no=4,
        mode="FREE_CHAT", entry_relationship_stage="STRANGER", turn_limit=None,
    ))
    await db.commit()

    async def not_ready(*args, **kwargs):
        return False

    monkeypatch.setattr(finalization_worker, "wait_for_pair", not_ready)
    with pytest.raises(ChatSettlementUnavailable):
        await service.start_or_resume_call(make_chat(), db, member_id=member.id, character_id=character.id)
    cleanup = await db.get(ChatRunFinalization, identity.run_id)
    assert old.status == "ended" and old.mission_cleared is None
    assert cleanup.close_without_settlement and not cleanup.force_finalize
    assert await relationship.get_stage(db, member_id=member.id, character_id=character.id) == 0


async def test_unready_free_chat_does_not_fall_back_to_mission(db, client):
    await _seed(db)
    await admin(db)
    chapter = await admin_calls.free_stage(db, 1)
    await db.delete(chapter)
    await db.commit()
    response = await _start(client)
    assert response.status_code == 409
    assert response.json()["code"] == "NORMAL_CALL_NOT_READY"
    assert await db.scalar(select(VideoChatting)) is None


async def test_admin_uses_normal_minute_billing_not_mission_charge(db, client):
    await _seed(db, credits=200)
    await admin(db)
    await _prices(db, start="70", per_minute="30")
    response = await _start(client)
    assert response.status_code == 201, response.text
    assert await _balance(db) == 170
    call = await db.get(VideoChatting, response.json()["call_id"])
    assert await call_billing.is_girlfriend_call(db, call)
