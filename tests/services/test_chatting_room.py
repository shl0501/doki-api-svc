"""회원·캐릭터당 방 1개 제약과 get-or-create 경합 흡수.

방을 만드는 두 경로(채팅 턴·통화 시작)가 같은 구현을 쓴다. 그 구현이 조회와 삽입
사이의 경합에서 500 으로 죽지 않고 남이 넣은 행을 돌려주는지, 그리고 중복 삽입을
저장소가 실제로 거부하는지를 여기서 본다.
"""

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models.character.character import Character
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.services import chatting_room as room_service
from app.services.chatting_room import get_or_create_room


async def _seed_member_and_character(db) -> None:
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, name="Vivian"))
    await db.flush()


async def test_get_or_create_room_is_single_per_member_character(db):
    await _seed_member_and_character(db)

    first = await get_or_create_room(db, member_id=1, character_id=1)
    second = await get_or_create_room(db, member_id=1, character_id=1)

    assert first.id == second.id
    assert await db.scalar(select(func.count()).select_from(ChattingRoom)) == 1
    assert await db.scalar(select(func.count()).select_from(MemberCharacter)) == 1


async def test_get_or_create_room_absorbs_a_losing_insert_race(db, monkeypatch):
    """조회와 삽입 사이에 남이 먼저 방을 넣은 경우 — 유니크 위반이 아니라 그 방을 돌려준다."""
    await _seed_member_and_character(db)
    # 남이 먼저 만든 관계 행과 방 (같은 회원·캐릭터).
    pair = MemberCharacter(member_id=1, character_id=1)
    db.add(pair)
    await db.flush()
    winner = ChattingRoom(member_character_id=pair.id, member_id=1, character_id=1)
    db.add(winner)
    await db.flush()

    real_room_for = room_service.room_for
    calls = {"count": 0}

    async def stale_first_lookup(db_, *, member_id, character_id):
        calls["count"] += 1
        if calls["count"] == 1:
            return None  # 남이 넣기 전의 읽기
        return await real_room_for(db_, member_id=member_id, character_id=character_id)

    monkeypatch.setattr(room_service, "room_for", stale_first_lookup)

    room = await get_or_create_room(db, member_id=1, character_id=1)

    assert room.id == winner.id
    assert calls["count"] >= 2  # 삽입 실패 뒤 재조회로 흡수했다
    assert await db.scalar(select(func.count()).select_from(ChattingRoom)) == 1


async def test_get_or_create_room_absorbs_a_losing_pair_race(db, monkeypatch):
    """관계 행(`uq_member_character_pair`) 경합도 재조회로 흡수한다."""
    await _seed_member_and_character(db)
    winner = MemberCharacter(member_id=1, character_id=1)
    db.add(winner)
    await db.flush()

    real_pair_for = room_service._pair_for
    calls = {"count": 0}

    async def stale_first_lookup(db_, *, member_id, character_id):
        calls["count"] += 1
        if calls["count"] == 1:
            return None
        return await real_pair_for(db_, member_id=member_id, character_id=character_id)

    monkeypatch.setattr(room_service, "_pair_for", stale_first_lookup)

    room = await get_or_create_room(db, member_id=1, character_id=1)

    assert room.member_character_id == winner.id
    assert calls["count"] >= 2
    assert await db.scalar(select(func.count()).select_from(MemberCharacter)) == 1


async def test_unique_constraint_rejects_a_duplicate_room(db):
    """방어 코드가 아니라 저장소가 중복을 거부한다."""
    await _seed_member_and_character(db)
    pair = MemberCharacter(member_id=1, character_id=1)
    db.add(pair)
    await db.flush()
    db.add(ChattingRoom(member_character_id=pair.id, member_id=1, character_id=1))
    await db.flush()

    db.add(ChattingRoom(member_character_id=pair.id, member_id=1, character_id=1))
    with pytest.raises(IntegrityError):
        await db.flush()
