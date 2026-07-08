from datetime import datetime, timezone

from app.models.character.character import Character
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.services.auth import create_access_token


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


async def _room(db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, voice_id=9, name="Vivian", handle="vivian_ai"))
    db.add(MemberCharacter(id=1, member_id=1, character_id=1))
    db.add(ChattingRoom(id=1, member_character_id=1, member_id=1, character_id=1))
    await db.flush()


async def test_messages_time_ordered(client, db):
    await _room(db)
    db.add(ChattingHistory(id=1, chatting_room_id=1, sender_type="user", message_type="text",
                           content="안녕", created_at=datetime(2026, 7, 8, 12, 0, tzinfo=timezone.utc)))
    db.add(ChattingHistory(id=2, chatting_room_id=1, sender_type="character", message_type="text",
                           content="반가워", created_at=datetime(2026, 7, 8, 12, 1, tzinfo=timezone.utc)))
    await db.flush()

    r = await client.get("/api/v1/conversations/1/messages", headers=_auth(1))
    assert r.status_code == 200
    msgs = r.json()["messages"]
    assert [m["content"] for m in msgs] == ["안녕", "반가워"]
    assert msgs[0]["role"] == "user"


async def test_call_lifecycle_writes_markers(client, db):
    await _room(db)

    started = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))
    assert started.status_code == 201
    call_id = started.json()["call_id"]
    assert started.json()["status"] == "active"

    ended = await client.post(f"/api/v1/calls/{call_id}/end", headers=_auth(1))
    assert ended.status_code == 200
    assert ended.json()["status"] == "ended"

    # 로그에 call_start / call_end 마커가 시간순으로 존재
    msgs = (await client.get("/api/v1/conversations/1/messages", headers=_auth(1))).json()["messages"]
    types = [m["message_type"] for m in msgs]
    assert "call_start" in types and "call_end" in types


async def test_conversations_list(client, db):
    await _room(db)
    db.add(ChattingHistory(id=1, chatting_room_id=1, sender_type="character", message_type="text",
                           content="영상통화를 요청했어요",
                           created_at=datetime(2026, 7, 8, 12, 0, tzinfo=timezone.utc)))
    await db.flush()
    r = await client.get("/api/v1/conversations", headers=_auth(1))
    assert r.status_code == 200
    conv = r.json()["conversations"][0]
    assert conv["character_id"] == 1
    assert conv["character_name"] == "Vivian"
    assert conv["preview"] == "영상통화를 요청했어요"


async def test_messages_requires_auth(client, db):
    await _room(db)
    r = await client.get("/api/v1/conversations/1/messages")
    assert r.status_code == 401
