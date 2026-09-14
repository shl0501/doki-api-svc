"""`video_chatting.status` 의 값 집합과 NOT NULL 을 모델 수준에서 못 박는다.

값 집합이 문서·CHECK 제약·Enum 에서 어긋나지 않는지, DB 가 규칙 밖 값을 실제로
거부하는지를 본다. 통화 시작·종료 흐름 자체는 `tests/routes/test_conversations_api.py`
가 API 로 지나간다.
"""

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.character.character import Character
from app.models.chatting.video_chatting import VideoChatting, VideoChattingStatus
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter


async def _pair(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, name="Vivian"))
    db.add(MemberCharacter(id=1, member_id=1, character_id=1))
    await db.flush()


def test_status_enum_and_constraint_agree():
    assert [status.value for status in VideoChattingStatus] == [
        "requested",
        "active",
        "ended",
        "declined",
    ]
    check = next(
        constraint
        for constraint in VideoChatting.__table__.constraints
        if constraint.name == "ck_video_chatting_status"
    )
    assert str(check.sqltext) == "status IN ('requested', 'active', 'ended', 'declined')"
    assert VideoChatting.__table__.c.status.nullable is False


@pytest.mark.parametrize("status", [status.value for status in VideoChattingStatus])
async def test_every_documented_status_is_accepted(db, status):
    await _pair(db)
    db.add(
        VideoChatting(
            id=1, member_character_id=1, member_id=1, character_id=1, status=status
        )
    )
    await db.flush()


async def test_status_outside_the_set_is_rejected(db):
    await _pair(db)
    db.add(
        VideoChatting(
            id=1,
            member_character_id=1,
            member_id=1,
            character_id=1,
            status="bogus",
        )
    )
    with pytest.raises(IntegrityError):
        await db.flush()


async def test_status_is_required(db):
    await _pair(db)
    db.add(
        VideoChatting(id=1, member_character_id=1, member_id=1, character_id=1)
    )
    with pytest.raises(IntegrityError):
        await db.flush()
