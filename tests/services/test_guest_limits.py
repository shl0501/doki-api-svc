"""게스트 체험 한도.

체험은 열어 두되 끝이 있어야 한다. 세는 일은 서버가 한다 — 앱에서만 막으면 재설치로
초기화되고, 몇 명이 벽에 닿았는지도 알 수 없다.
"""

import pytest
from app.errors import DomainError

from app.models.character.character import Character
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.services.character import chat_svc
from app.services.conversation.service import start_call, start_or_resume_call
from app.services.member import guest_limits
from tests.app_settings_seed import TEST_VALUES, set_app_setting
from tests.chat_clients import make_chat

#: 스위트가 넣는 `guest.call_limit` 행의 값.
GUEST_CALL_LIMIT = int(TEST_VALUES["guest.call_limit"])


async def _seed(db, *, status: str):
    db.add(Member(id=1, nickname=None, status=status))
    db.add(Character(id=1, name="이서연", handle="lee-seoyeon"))
    await db.flush()
    db.add(MemberCharacter(id=1, member_id=1, character_id=1))
    await db.flush()


@pytest.mark.asyncio
async def test_guest_is_blocked_after_three_calls(db):
    """세 번째까지는 열리고 네 번째에서 가입을 청한다."""
    await _seed(db, status="guest")

    for _ in range(GUEST_CALL_LIMIT):
        call = await start_call(make_chat(), db, member_id=1, character_id=1)
        await db.flush()
        call.status = "ended"
        await db.flush()

    with pytest.raises(DomainError) as exc:
        await start_call(make_chat(), db, member_id=1, character_id=1)

    assert exc.value.status_code == 403
    # 앱이 무엇 때문에 막혔는지 알아야 가입 화면을 띄운다.
    assert exc.value.detail["code"] == "GUEST_CALL_LIMIT_REACHED"
    assert exc.value.detail["limit"] == GUEST_CALL_LIMIT


@pytest.mark.asyncio
async def test_member_is_not_limited(db):
    """가입한 회원에게는 한도가 없다."""
    await _seed(db, status="active")

    for _ in range(GUEST_CALL_LIMIT + 2):
        call = await start_call(make_chat(), db, member_id=1, character_id=1)
        await db.flush()
        call.status = "ended"
        await db.flush()

    assert await guest_limits.is_guest(db, 1) is False


@pytest.mark.asyncio
async def test_anonymous_counts_as_guest(db):
    """로그인하지 않은 사람도 게스트다 — 둘 다 아직 가입하지 않은 사람이다."""
    assert await guest_limits.is_guest(db, None) is True


@pytest.mark.asyncio
async def test_guest_can_resume_last_allowed_call(db):
    await _seed(db, status="guest")
    for _ in range(GUEST_CALL_LIMIT - 1):
        previous = await start_call(make_chat(), db, member_id=1, character_id=1)
        previous.status = "ended"
        await db.flush()
    last = await start_call(make_chat(), db, member_id=1, character_id=1)
    resumed = await start_or_resume_call(make_chat(), db, member_id=1, character_id=1)
    assert resumed.call.id == last.id
    assert await guest_limits.calls_used(db, 1) == 3
    last.status = "ended"
    await db.flush()
    with pytest.raises(DomainError) as exc:
        await start_call(make_chat(), db, member_id=1, character_id=1)
    assert exc.value.detail["code"] == "GUEST_CALL_LIMIT_REACHED"


@pytest.mark.asyncio
async def test_reentering_after_talking_resumes_the_same_call(db, monkeypatch):
    """한 마디라도 나눴고 run 이 살아 있으면 다시 들어가는 것은 **같은 판**이다.

    2026-09-22 이어하기 결정(docs/superpowers/specs/2026-09-22-resumable-call-design.md).
    정산·포기 전까지 통화는 active 로 남고 재진입은 같은 call_id·같은 run 으로 돌아간다.
    게스트 통화 횟수는 새 행이 생길 때만 늘므로 이어하기는 횟수를 쓰지 않는다.
    """
    import uuid

    from app.services.conversation import finalization
    from app.services.conversation.finalization_types import RunIdentity

    await _seed(db, status="active")
    first = await start_call(make_chat(), db, member_id=1, character_id=1)
    await db.flush()
    identity = RunIdentity("run-A", 1, 1, uuid.uuid4())
    await finalization.create_call_intent(db, call_id=first.id)
    await finalization.bind_call_run(db, call_id=first.id, identity=identity)
    await db.commit()

    async def read(chat, member_id, run_id):
        assert (member_id, run_id) == (1, "run-A")
        return chat_svc.liveness_of(
            {"chapter": {"status": "ACTIVE", "turnLimit": 10}, "turn": {"used": 3, "remaining": 7}}
        )

    monkeypatch.setattr(chat_svc, "run_liveness", read)
    second = await start_or_resume_call(make_chat(), db, member_id=1, character_id=1)
    assert second.call.id == first.id
    assert second.resumed is True
    assert second.call.status == "active"
    assert await guest_limits.calls_used(db, 1) == 1


@pytest.mark.asyncio
async def test_duplicate_request_before_talking_reuses_the_call(db):
    """아직 아무 말도 안 했으면 재시도로 본다 — 판을 둘 만들지 않는다."""
    await _seed(db, status="active")
    first = await start_call(make_chat(), db, member_id=1, character_id=1)
    await db.flush()

    second = await start_or_resume_call(make_chat(), db, member_id=1, character_id=1)
    assert second.call.id == first.id
    # run 이 아직 안 묶였으면 이어하기가 아니라 같은 화면의 재시도다.
    assert second.resumed is False


@pytest.mark.asyncio
async def test_guest_limit_follows_the_database_row(db):
    """한도는 DB 행이 정한다. 행을 바꾸면 배포 없이 벽의 위치가 바뀐다."""
    await _seed(db, status="guest")
    await set_app_setting(db, "guest.call_limit", "1")

    call = await start_call(make_chat(), db, member_id=1, character_id=1)
    await db.flush()
    call.status = "ended"
    await db.flush()

    with pytest.raises(DomainError) as exc:
        await start_call(make_chat(), db, member_id=1, character_id=1)

    assert exc.value.detail["code"] == "GUEST_CALL_LIMIT_REACHED"
    assert exc.value.detail["limit"] == 1
