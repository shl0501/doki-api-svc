import pytest
from sqlalchemy.exc import IntegrityError

from app.models.character.character import Character
from app.models.character.character_follow import CharacterFollow
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.models.chatting.video_chatting import VideoChatting


async def _make_room(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, voice_id=999, name="Vivian"))
    db.add(MemberCharacter(id=1, member_id=1, character_id=1))
    room = ChattingRoom(id=1, member_character_id=1, member_id=1, character_id=1)
    db.add(room)
    await db.flush()
    return room


async def test_call_marker_row_links_session(db):
    room = await _make_room(db)
    call = VideoChatting(
        id=77, member_character_id=1, member_id=1, character_id=1, status="active"
    )
    db.add(call)
    await db.flush()

    marker = ChattingHistory(
        id=100,
        chatting_room_id=room.id,
        sender_type="system",
        message_type="call_start",
        video_chatting_id=call.id,
    )
    db.add(marker)
    await db.flush()

    assert marker.created_at is not None
    assert marker.video_chatting_id == 77


async def test_text_message_has_created_at(db):
    room = await _make_room(db)
    msg = ChattingHistory(
        id=101, chatting_room_id=room.id, sender_type="user",
        message_type="text", content="안녕",
    )
    db.add(msg)
    await db.flush()
    assert msg.created_at is not None
    assert msg.video_chatting_id is None


def test_video_chatting_history_removed():
    import app.models as models
    assert not hasattr(models, "VideoChattingHistory")


async def test_deleting_call_session_preserves_marker(db):
    room = await _make_room(db)
    call = VideoChatting(
        id=77, member_character_id=1, member_id=1, character_id=1, status="ended"
    )
    db.add(call)
    await db.flush()
    marker = ChattingHistory(
        id=100,
        chatting_room_id=room.id,
        sender_type="system",
        message_type="call_start",
        video_chatting_id=77,
    )
    db.add(marker)
    await db.flush()

    await db.delete(call)
    await db.flush()
    await db.refresh(marker)
    assert marker.video_chatting_id is None


async def test_character_follow_unique_per_member(db):
    await _make_room(db)  # member 1, character 1 생성됨
    db.add(CharacterFollow(id=1, member_id=1, character_id=1))
    await db.flush()

    db.add(CharacterFollow(id=2, member_id=1, character_id=1))
    with pytest.raises(IntegrityError):
        await db.flush()
