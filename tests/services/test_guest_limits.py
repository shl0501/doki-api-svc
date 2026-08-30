"""게스트 체험 한도.

체험은 열어 두되 끝이 있어야 한다. 세는 일은 서버가 한다 — 앱에서만 막으면 재설치로
초기화되고, 몇 명이 벽에 닿았는지도 알 수 없다.
"""

import pytest
from fastapi import HTTPException

from app.models.character.character import Character
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.models.media.voice import Voice
from app.services.conversation.service import start_call
from app.services.member import guest_limits


async def _seed(db, *, status: str):
    db.add(Voice(id=1, description="v"))
    db.add(Member(id=1, nickname=None, status=status))
    db.add(Character(id=1, voice_id=1, name="이서연", handle="lee-seoyeon"))
    await db.flush()
    db.add(MemberCharacter(id=1, member_id=1, character_id=1))
    await db.flush()


@pytest.mark.asyncio
async def test_guest_is_blocked_after_three_calls(db):
    """세 번째까지는 열리고 네 번째에서 가입을 청한다."""
    await _seed(db, status="guest")

    for _ in range(guest_limits.GUEST_CALL_LIMIT):
        call = await start_call(db, member_id=1, character_id=1)
        await db.flush()
        call.status = "ended"
        await db.flush()

    with pytest.raises(HTTPException) as exc:
        await start_call(db, member_id=1, character_id=1)

    assert exc.value.status_code == 403
    # 앱이 무엇 때문에 막혔는지 알아야 가입 화면을 띄운다.
    assert exc.value.detail["code"] == "GUEST_CALL_LIMIT_REACHED"
    assert exc.value.detail["limit"] == guest_limits.GUEST_CALL_LIMIT


@pytest.mark.asyncio
async def test_member_is_not_limited(db):
    """가입한 회원에게는 한도가 없다."""
    await _seed(db, status="active")

    for _ in range(guest_limits.GUEST_CALL_LIMIT + 2):
        call = await start_call(db, member_id=1, character_id=1)
        await db.flush()
        call.status = "ended"
        await db.flush()

    assert await guest_limits.is_guest(db, 1) is False


@pytest.mark.asyncio
async def test_anonymous_counts_as_guest(db):
    """로그인하지 않은 사람도 게스트다 — 둘 다 아직 가입하지 않은 사람이다."""
    assert await guest_limits.is_guest(db, None) is True


@pytest.mark.asyncio
async def test_reentering_after_talking_starts_a_new_call(db):
    """한 마디라도 나눴으면 다시 들어가는 것은 **새 도전**이다.

    스테이지는 들어갈 때마다 처음부터다. 예전에는 "연 지 30초 안"이면 같은 판으로 봐서,
    나갔다 바로 들어오면 지난 대화가 이어졌다 — 캐릭터가 "아까도 인사하셨는데" 라고 했다.
    그 경로는 `reset_for_new_call` 앞에서 돌아가 판도 안 접혔다.
    """
    from app.models.chatting.chatting_history import ChattingHistory
    from app.services.conversation.service import _ensure_room

    await _seed(db, status="active")
    first = await start_call(db, member_id=1, character_id=1)
    await db.flush()

    room = await _ensure_room(db, 1, 1)
    db.add(
        ChattingHistory(
            chatting_room_id=room.id,
            sender_type="user",
            message_type="text",
            content="안녕하세요",
        )
    )
    await db.flush()

    second = await start_call(db, member_id=1, character_id=1)
    assert second.id != first.id
    assert first.status == "ended"


@pytest.mark.asyncio
async def test_duplicate_request_before_talking_reuses_the_call(db):
    """아직 아무 말도 안 했으면 재시도로 본다 — 판을 둘 만들지 않는다."""
    await _seed(db, status="active")
    first = await start_call(db, member_id=1, character_id=1)
    await db.flush()

    second = await start_call(db, member_id=1, character_id=1)
    assert second.id == first.id
