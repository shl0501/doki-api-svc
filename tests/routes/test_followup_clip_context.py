"""클립 선택이 참고하는 대화 맥락의 경계.

앱이 유저 발화를 실어 보내면 그 두 줄만 본다. 못 실어 보내는 옛 버전이면 DB 를
읽는데, 그때 **이번 판의 이력만** 봐야 한다. `chatting_history` 는 방 단위로 쌓여
지난 통화까지 들어 있고, 판이 바뀌면 관계도 상황도 새로 시작하기 때문이다.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.api.routes import characters as characters_route
from app.models.character.character import Character
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter


async def _seed(db):
    member = Member(id=1, nickname="tester")
    character = Character(id=1, is_active=True, voice_id=1, name="이서연", handle="lee-seoyeon")
    db.add_all([member, character])
    await db.flush()
    link = MemberCharacter(id=1, member_id=1, character_id=1)
    db.add(link)
    await db.flush()
    room = ChattingRoom(id=1, member_id=1, character_id=1, member_character_id=link.id)
    db.add(room)
    await db.flush()
    return member, character, room


@pytest.mark.asyncio
async def test_run_boundary_excludes_the_previous_call(db):
    """지난 판의 말은 경계 밖이다."""
    await _seed(db)
    now = datetime.now(timezone.utc)

    # 지난 판 — 한참 전.
    db.add(ChatStreamTurn(
        id="turn-old", member_id=1, character_id=1, chatting_room_id=1,
        client_message_id="c-old", user_message="지난 판", chat_svc_run_id="run-old",
        status="completed", created_at=now - timedelta(hours=2),
    ))
    db.add(ChattingHistory(
        chatting_room_id=1, sender_type="character", message_type="text",
        content="지난 판의 웃긴 이야기", created_at=now - timedelta(hours=2),
    ))
    # 이번 판.
    db.add(ChatStreamTurn(
        id="turn-new", member_id=1, character_id=1, chatting_room_id=1,
        client_message_id="c-new", user_message="이번 판", chat_svc_run_id="run-new",
        status="completed", created_at=now - timedelta(minutes=1),
    ))
    db.add(ChattingHistory(
        chatting_room_id=1, sender_type="character", message_type="text",
        content="이번 판의 첫 마디", created_at=now - timedelta(minutes=1),
    ))
    await db.flush()

    since = await characters_route._current_run_started_at(db, 1, 1)

    assert since is not None
    # 이번 판의 첫 턴 시각이다 — 지난 판의 말(2시간 전)은 이보다 앞선다.
    #
    # SQLite 는 시간대를 떼고 돌려주므로 여기서 다시 붙여 비교한다. 운영(Postgres)
    # 에서는 그대로 aware 로 온다.
    aware = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
    assert aware > now - timedelta(hours=1)


@pytest.mark.asyncio
async def test_no_run_means_no_boundary(db):
    """판을 모르면 경계를 두지 않는다.

    스트림을 안 쓰는 옛 경로에는 판이 없다. 없는 경계를 지어내는 것보다 예전처럼
    방 전체를 보는 편이 낫다.
    """
    await _seed(db)

    assert await characters_route._current_run_started_at(db, 1, 1) is None
