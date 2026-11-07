from uuid import UUID
import base64
import json
from datetime import datetime, timezone

import pytest

from sqlalchemy import select

from app.models.character.character import Character
from app.models.character.character_profile_card import CharacterProfileCard
from app.models.character.character_stage import CharacterStage
from app.models.character.character_voice import CharacterVoice, CharacterVoiceLanguage
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.models.chatting.video_chatting import VideoChatting
from app.services.auth import create_access_token
from app.services.character import chat_svc
from app.services.character.chat_svc import Settlement
from app.services.chat_stream.ledger import ChatStreamLedger
from tests.chat_clients import same_chat


def _auth(mid):
    return {"Authorization": f"Bearer {create_access_token(mid)}"}


def _cursor(payload):
    return base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode()
    ).decode()


def _cursor_payload(cursor):
    return json.loads(base64.urlsafe_b64decode(cursor.encode() + b"=="))


KO_VOICE = "61a12029-bc92-4753-97b5-1eb3c71b962c"
PREFERRED_LOCALES = {"ko": "ko-KR", "en": "en-US", "ja": "ja-JP", "hi": "hi-IN"}


async def _room(db, *, locale: str = "ko", voice_languages: tuple[str, ...] = ("ko",)):
    db.add(Member(id=1, status="active", preferred_locale=PREFERRED_LOCALES[locale]))
    # 위임 캐릭터의 통화는 계정 콘텐츠 언어의 Voice 가 있어야 열린다(ADR-0025).
    db.add(CharacterVoice(id=1, name="vivian_ai"))
    db.add_all(
        [
            CharacterVoiceLanguage(character_voice_id=1, language=tag, voice_id=UUID(KO_VOICE))
            for tag in voice_languages
        ]
    )
    db.add(
        Character(
            id=1, name="Vivian", handle="vivian_ai", chat_enabled=True, voice_id=1
        )
    )
    db.add(MemberCharacter(id=1, member_id=1, character_id=1))
    db.add(ChattingRoom(id=1, member_character_id=1, member_id=1, character_id=1))
    # 정산 원장이 "어느 챕터를 깼나"를 우리 카탈로그로 푼다(ADR-0017) — 챕터 행이
    # 없으면 반영할 자리가 없다.
    db.add_all(
        [
            CharacterStage(character_id=1, stage_uid=UUID(f"{number}1111111-1111-4111-8111-111111111111"), mode="MISSION" if number <= 3 else "FREE_CHAT", entry_relationship_stage={1: "STRANGER", 2: "ACQUAINTANCE", 3: "FLIRTING"}.get(number, "DATING"), title=f"{number}장", goal=f"{number}장 목표", turn_limit=15 if number <= 3 else None, stage_no=number)
            for number in (1, 2, 3, 4)
        ]
    )
    await db.flush()


@pytest.mark.usefixtures("finalization_runtime")
async def test_web_can_start_call_when_only_call_flag_is_off(client, db):
    await _room(db)
    character = await db.get(Character, 1)
    character.call_enabled = False
    await db.flush()

    web_headers = {**_auth(1), "X-Client-Platform": "web"}
    profile = await client.get("/api/v1/characters/1", headers=web_headers)
    assert profile.status_code == 200
    assert profile.json()["call_enabled"] is True

    ios_headers = {**_auth(1), "X-Client-Platform": "ios"}
    profile = await client.get("/api/v1/characters/1", headers=ios_headers)
    assert profile.json()["call_enabled"] is False
    rejected = await client.post("/api/v1/conversations/1/calls", headers=ios_headers)
    assert rejected.status_code == 409

    # 안드로이드는 `android.all_characters_enabled`(처음 값 true)면 웹 규칙, 끄면 앱 규칙이다.
    from tests.app_settings_seed import set_app_setting

    android_headers = {**_auth(1), "X-Client-Platform": "android"}
    profile = await client.get("/api/v1/characters/1", headers=android_headers)
    assert profile.json()["call_enabled"] is True
    await set_app_setting(db, "android.all_characters_enabled", "false")
    profile = await client.get("/api/v1/characters/1", headers=android_headers)
    assert profile.json()["call_enabled"] is False
    rejected = await client.post("/api/v1/conversations/1/calls", headers=android_headers)
    assert rejected.status_code == 409

    started = await client.post("/api/v1/conversations/1/calls", headers=web_headers)
    assert started.status_code == 201


async def test_web_cannot_start_call_without_chat_backend(client, db):
    await _room(db)
    character = await db.get(Character, 1)
    character.call_enabled = False
    character.chat_enabled = False
    await db.flush()

    headers = {**_auth(1), "X-Client-Platform": "web"}
    profile = await client.get("/api/v1/characters/1", headers=headers)
    assert profile.json()["call_enabled"] is False
    rejected = await client.post("/api/v1/conversations/1/calls", headers=headers)
    assert rejected.status_code == 409


async def test_chat_room_preferences_and_leave_preserve_history(client, db):
    await _room(db)
    db.add(ChattingHistory(
        id=99, chatting_room_id=1, sender_type="user", message_type="text",
        content="남겨 둘 대화", created_at=datetime(2026, 7, 8, 12, 0, tzinfo=timezone.utc),
    ))
    await db.flush()

    initial = await client.get("/api/v1/conversations/1/preferences", headers=_auth(1))
    assert initial.status_code == 200
    assert initial.json() == {"is_pinned": False, "notifications_muted": False}

    changed = await client.patch(
        "/api/v1/conversations/1/preferences",
        json={"is_pinned": True, "notifications_muted": True}, headers=_auth(1),
    )
    assert changed.status_code == 200
    assert changed.json() == {"is_pinned": True, "notifications_muted": True}
    listing = await client.get("/api/v1/conversations", headers=_auth(1))
    assert listing.json()["conversations"][0]["is_pinned"] is True

    left = await client.post("/api/v1/conversations/1/leave", headers=_auth(1))
    assert left.status_code == 204
    listing = await client.get("/api/v1/conversations", headers=_auth(1))
    assert listing.json()["conversations"] == []
    history = await client.get("/api/v1/conversations/1/messages", headers=_auth(1))
    assert history.status_code == 200
    assert history.json()["messages"][0]["content"] == "남겨 둘 대화"
    after = await client.get("/api/v1/conversations/1/preferences", headers=_auth(1))
    assert after.json() == {"is_pinned": False, "notifications_muted": True}


async def test_pinned_room_precedes_newer_conversation(client, db):
    await _room(db)
    db.add(Character(id=2, name="Mina", handle="mina", chat_enabled=False))
    db.add(MemberCharacter(id=2, member_id=1, character_id=2))
    db.add(ChattingRoom(id=2, member_character_id=2, member_id=1, character_id=2))
    db.add_all([
        ChattingHistory(id=101, chatting_room_id=1, sender_type="user", message_type="text",
                        content="old", created_at=datetime(2026, 7, 8, 12, 0, tzinfo=timezone.utc)),
        ChattingHistory(id=102, chatting_room_id=2, sender_type="user", message_type="text",
                        content="new", created_at=datetime(2026, 7, 8, 13, 0, tzinfo=timezone.utc)),
    ])
    await db.flush()
    before = await client.get("/api/v1/conversations", headers=_auth(1))
    assert [row["character_id"] for row in before.json()["conversations"]] == [2, 1]
    changed = await client.patch("/api/v1/conversations/1/preferences", json={"is_pinned": True}, headers=_auth(1))
    assert changed.status_code == 200
    after = await client.get("/api/v1/conversations", headers=_auth(1))
    assert [row["character_id"] for row in after.json()["conversations"]] == [1, 2]


async def test_room_preferences_are_scoped_to_the_authenticated_member(client, db):
    await _room(db)
    db.add(Member(id=2, email="other@example.com", nickname="other"))
    await db.flush()
    saved = await client.patch("/api/v1/conversations/1/preferences",
                               json={"is_pinned": True, "notifications_muted": True}, headers=_auth(1))
    assert saved.status_code == 200
    other = await client.get("/api/v1/conversations/1/preferences", headers=_auth(2))
    assert other.status_code == 200
    assert other.json() == {"is_pinned": False, "notifications_muted": False}
    left = await client.post("/api/v1/conversations/1/leave", headers=_auth(2))
    assert left.status_code == 204
    owner = await client.get("/api/v1/conversations/1/preferences", headers=_auth(1))
    assert owner.json() == {"is_pinned": True, "notifications_muted": True}
    assert (await db.get(ChattingRoom, 1)).hidden_at is None
    anonymous = await client.patch("/api/v1/conversations/1/preferences", json={"is_pinned": False})
    assert anonymous.status_code == 401


async def test_left_room_reappears_after_a_new_message(client, db):
    from datetime import timedelta
    await _room(db)
    left = await client.post("/api/v1/conversations/1/leave", headers=_auth(1))
    assert left.status_code == 204
    room = await db.get(ChattingRoom, 1)
    db.add(ChattingHistory(id=100, chatting_room_id=1, sender_type="character", message_type="text",
                          content="새 대화", created_at=room.hidden_at + timedelta(seconds=1)))
    await db.flush()
    listing = await client.get("/api/v1/conversations", headers=_auth(1))
    assert listing.status_code == 200
    assert [row["character_id"] for row in listing.json()["conversations"]] == [1]


@pytest.mark.parametrize("marker", ["call_start", "call_end", "call_leave"])
async def test_left_room_stays_hidden_after_only_a_call_marker(client, db, marker):
    from datetime import timedelta
    await _room(db)
    left = await client.post("/api/v1/conversations/1/leave", headers=_auth(1))
    assert left.status_code == 204
    room = await db.get(ChattingRoom, 1)
    db.add(ChattingHistory(id=100, chatting_room_id=1, sender_type="system", message_type=marker,
                          created_at=room.hidden_at + timedelta(seconds=1),
                          occurred_at=room.hidden_at + timedelta(seconds=1)))
    await db.flush()
    listing = await client.get("/api/v1/conversations", headers=_auth(1))
    assert listing.status_code == 200
    assert listing.json()["conversations"] == []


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


async def test_public_history_and_preview_hydrate_stream_references(
    client, db, monkeypatch
):
    await _room(db)
    admitted = await ChatStreamLedger.admit(
        db,
        member_id=1,
        character_id=1,
        chatting_room_id=1,
        client_message_id="client/with%path",
        user_message="hello\n  wide world",
    )
    turn = admitted.turn
    turn.chat_svc_run_id = "run-1"
    turn.generation_job_id = "job-1"
    turn.generation_attempt = 1
    turn.execution_mode = "inline"
    turn.status = "completed"
    turn.last_event_id = 7
    turn.terminal_event_id = 7
    db.add_all(
        [
            ChattingHistory(
                chatting_room_id=1,
                chat_stream_turn_id=turn.id,
                chat_segment_index=-1,
                sender_type="user",
                message_type="text",
                content=None,
                occurred_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
            ),
            ChattingHistory(
                chatting_room_id=1,
                chat_stream_turn_id=turn.id,
                chat_segment_index=0,
                sender_type="character",
                message_type="text",
                content=None,
                occurred_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
            ),
        ]
    )
    await db.commit()

    async def lookup(chat, member_id, run_id, client_message_id):
        assert (member_id, run_id, client_message_id) == (
            1,
            "run-1",
            "client/with%path",
        )
        return 200, {
            "runId": "run-1",
            "clientMessageId": "client/with%path",
            "generationJobId": "job-1",
            "turnNo": 1,
            "attempt": 1,
            "executionMode": "inline",
            "status": "ready",
            "userMessage": "hello wide world",
            "terminal": {
                "eventId": 7,
                "eventType": "output_ready",
                "occurredAt": "2026-09-04T12:00:00Z",
                "data": {
                    "turnNo": 1,
                    "segments": [{"segmentId": "s-1", "text": "reply"}],
                },
            },
        }

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    messages = await client.get(
        "/api/v1/conversations/1/messages", headers=_auth(1)
    )
    conversations = await client.get("/api/v1/conversations", headers=_auth(1))

    assert messages.status_code == 200
    assert [item["content"] for item in messages.json()["messages"]] == [
        "hello wide world",
        "reply",
    ]
    assert conversations.status_code == 200
    assert conversations.json()["conversations"][0]["preview"] == "reply"
    stored = list(
        await db.scalars(
            select(ChattingHistory).order_by(ChattingHistory.chat_segment_index)
        )
    )
    assert [row.content for row in stored] == [None, None]


async def test_pending_turn_missing_in_chat_does_not_hide_legacy_history(
    client, db, monkeypatch
):
    await _room(db)
    db.add(
        ChattingHistory(
            id=1,
            chatting_room_id=1,
            sender_type="character",
            message_type="text",
            content="older history",
            created_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
        )
    )
    admitted = await ChatStreamLedger.admit(
        db,
        member_id=1,
        character_id=1,
        chatting_room_id=1,
        client_message_id="not-dispatched",
        user_message="new message",
    )
    admitted.turn.chat_svc_run_id = "run-not-dispatched"
    await db.commit()

    async def missing(chat, member_id, run_id, client_message_id):  # noqa: ARG001
        return 404, None

    monkeypatch.setattr(chat_svc, "generation_result", missing)
    response = await client.get(
        "/api/v1/conversations/1/messages", headers=_auth(1)
    )

    assert response.status_code == 200
    assert [item["content"] for item in response.json()["messages"]] == [
        "older history"
    ]


@pytest.mark.parametrize(
    "unrelated_result",
    [
        (404, None),
        (None, None),
        (200, {"runId": "run-unrelated", "terminal": "malformed"}),
    ],
    ids=["missing", "unavailable", "malformed"],
)
@pytest.mark.parametrize(
    "path", ["/api/v1/conversations/1/messages", "/api/v1/conversations"]
)
async def test_unrelated_pending_reconciliation_cannot_hide_selected_history(
    client, db, monkeypatch, unrelated_result, path
):
    await _room(db)
    selected = await ChatStreamLedger.admit(
        db,
        member_id=1,
        character_id=1,
        chatting_room_id=1,
        client_message_id="selected",
        user_message="selected user message",
    )
    selected.turn.chat_svc_run_id = "run-selected"
    selected.turn.generation_job_id = "job-selected"
    selected.turn.generation_attempt = 1
    selected.turn.execution_mode = "inline"
    selected.turn.status = "completed"
    selected.turn.last_event_id = 7
    selected.turn.terminal_event_id = 7
    db.add_all(
        [
            ChattingHistory(
                chatting_room_id=1,
                sender_type="user",
                message_type="text",
                content="legacy message",
                occurred_at=datetime(2026, 9, 4, 11, 59, tzinfo=timezone.utc),
            ),
            ChattingHistory(
                chatting_room_id=1,
                chat_stream_turn_id=selected.turn.id,
                chat_segment_index=0,
                sender_type="character",
                message_type="text",
                content=None,
                occurred_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
            ),
        ]
    )
    unrelated = await ChatStreamLedger.admit(
        db,
        member_id=1,
        character_id=1,
        chatting_room_id=1,
        client_message_id="unrelated",
        user_message="unrelated pending message",
    )
    unrelated.turn.chat_svc_run_id = "run-unrelated"
    await db.commit()

    async def lookup(chat, member_id, run_id, client_message_id):
        if client_message_id == "unrelated":
            return unrelated_result
        assert (member_id, run_id, client_message_id) == (
            1,
            "run-selected",
            "selected",
        )
        return 200, {
            "runId": "run-selected",
            "clientMessageId": "selected",
            "generationJobId": "job-selected",
            "turnNo": 1,
            "attempt": 1,
            "executionMode": "inline",
            "status": "ready",
            "userMessage": "selected user message",
            "terminal": {
                "eventId": 7,
                "eventType": "output_ready",
                "occurredAt": "2026-09-04T12:00:00Z",
                "data": {
                    "turnNo": 1,
                    "segments": [{"segmentId": "s-1", "text": "selected reply"}],
                },
            },
        }

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    response = await client.get(path, headers=_auth(1))

    assert response.status_code == 200
    if path.endswith("/messages"):
        assert [item["content"] for item in response.json()["messages"]] == [
            "legacy message",
            "selected reply",
        ]
    else:
        assert response.json()["conversations"][0]["preview"] == "selected reply"


@pytest.mark.parametrize(
    "path", ["/api/v1/conversations/1/messages", "/api/v1/conversations"]
)
async def test_invalid_selected_reference_still_fails_history_strictly(
    client, db, monkeypatch, path
):
    await _room(db)
    selected = await ChatStreamLedger.admit(
        db,
        member_id=1,
        character_id=1,
        chatting_room_id=1,
        client_message_id="selected-invalid",
        user_message="selected user message",
    )
    selected.turn.chat_svc_run_id = "run-selected"
    selected.turn.generation_job_id = "job-selected"
    selected.turn.generation_attempt = 1
    selected.turn.execution_mode = "inline"
    selected.turn.status = "completed"
    selected.turn.last_event_id = 7
    selected.turn.terminal_event_id = 7
    db.add(
        ChattingHistory(
            chatting_room_id=1,
            chat_stream_turn_id=selected.turn.id,
            chat_segment_index=0,
            sender_type="character",
            message_type="text",
            content=None,
            occurred_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
        )
    )
    await db.commit()

    async def malformed(*_args):
        return 200, {"runId": "wrong-run", "terminal": "malformed"}

    monkeypatch.setattr(chat_svc, "generation_result", malformed)
    response = await client.get(path, headers=_auth(1))

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "CHAT_HISTORY_INVALID_RESULT"


async def test_messages_are_ordered_by_occurrence_not_insert_time(client, db):
    await _room(db)
    db.add_all(
        [
            ChattingHistory(
                id=1,
                chatting_room_id=1,
                sender_type="user",
                message_type="text",
                content="occurred-first",
                occurred_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
                created_at=datetime(2026, 9, 4, 12, 2, tzinfo=timezone.utc),
            ),
            ChattingHistory(
                id=2,
                chatting_room_id=1,
                sender_type="character",
                message_type="text",
                content="occurred-second",
                occurred_at=datetime(2026, 9, 4, 12, 1, tzinfo=timezone.utc),
                created_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
            ),
        ]
    )
    await db.flush()

    response = await client.get(
        "/api/v1/conversations/1/messages", headers=_auth(1)
    )

    assert response.status_code == 200
    assert [message["content"] for message in response.json()["messages"]] == [
        "occurred-first",
        "occurred-second",
    ]
    assert [message["created_at"] for message in response.json()["messages"]] == [
        "2026-09-04T12:00:00Z",
        "2026-09-04T12:01:00Z",
    ]


async def test_cursor_uses_occurrence_time_and_id_as_a_compound_key(client, db):
    await _room(db)
    occurred_at = datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc)
    for history_id in range(1, 4):
        db.add(
            ChattingHistory(
                id=history_id,
                chatting_room_id=1,
                sender_type="user",
                message_type="text",
                content=f"m{history_id}",
                occurred_at=occurred_at,
                created_at=occurred_at,
            )
        )
    await db.flush()

    first = await client.get(
        "/api/v1/conversations/1/messages",
        params={"limit": 2},
        headers=_auth(1),
    )

    assert first.status_code == 200
    first_body = first.json()
    assert [message["id"] for message in first_body["messages"]] == [2, 3]
    assert _cursor_payload(first_body["next_cursor"]) == {
        "occurred_at": "2026-09-04T12:00:00+00:00",
        "id": 2,
    }

    second = await client.get(
        "/api/v1/conversations/1/messages",
        params={"limit": 2, "cursor": first_body["next_cursor"]},
        headers=_auth(1),
    )

    assert second.status_code == 200
    all_ids = [
        *[message["id"] for message in second.json()["messages"]],
        *[message["id"] for message in first_body["messages"]],
    ]
    assert all_ids == [1, 2, 3]
    assert len(all_ids) == len(set(all_ids))


async def test_messages_fall_back_to_created_at_when_occurrence_is_null(client, db):
    await _room(db)
    fallback_time = datetime(2026, 9, 4, 11, 59, tzinfo=timezone.utc)
    db.add_all(
        [
            ChattingHistory(
                id=1,
                chatting_room_id=1,
                sender_type="user",
                message_type="text",
                content="legacy",
                occurred_at=None,
                created_at=fallback_time,
            ),
            ChattingHistory(
                id=2,
                chatting_room_id=1,
                sender_type="character",
                message_type="text",
                content="new",
                occurred_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
                created_at=datetime(2026, 9, 4, 11, 0, tzinfo=timezone.utc),
            ),
        ]
    )
    await db.flush()

    response = await client.get(
        "/api/v1/conversations/1/messages", headers=_auth(1)
    )

    assert response.status_code == 200
    messages = response.json()["messages"]
    assert [message["content"] for message in messages] == ["legacy", "new"]
    assert messages[0]["created_at"] == "2026-09-04T11:59:00Z"


async def test_legacy_id_only_cursor_remains_valid(client, db):
    await _room(db)
    for history_id, minute in ((1, 0), (2, 2), (3, 1)):
        logical_time = datetime(2026, 9, 4, 12, minute, tzinfo=timezone.utc)
        db.add(
            ChattingHistory(
                id=history_id,
                chatting_room_id=1,
                sender_type="user",
                message_type="text",
                content=f"m{history_id}",
                occurred_at=logical_time,
                created_at=logical_time,
            )
        )
    await db.flush()

    response = await client.get(
        "/api/v1/conversations/1/messages",
        params={"cursor": _cursor({"id": 2})},
        headers=_auth(1),
    )

    assert response.status_code == 200
    assert [message["id"] for message in response.json()["messages"]] == [1, 3]


@pytest.mark.parametrize(
    "payload",
    [
        {"occurred_at": "2026-09-04T12:00:00+00:00"},
        {"occurred_at": "not-a-time", "id": 2},
        {"occurred_at": "2026-09-04T12:00:00+00:00", "id": "not-an-id"},
    ],
)
async def test_malformed_compound_cursor_is_rejected(client, db, payload):
    await _room(db)

    response = await client.get(
        "/api/v1/conversations/1/messages",
        params={"cursor": _cursor(payload)},
        headers=_auth(1),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "cursor가 유효하지 않습니다."


async def test_timezone_naive_compound_cursor_is_rejected(client, db):
    await _room(db)

    response = await client.get(
        "/api/v1/conversations/1/messages",
        params={
            "cursor": _cursor({"occurred_at": "2026-09-04T12:00:00", "id": 2})
        },
        headers=_auth(1),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "cursor가 유효하지 않습니다."


async def test_compound_cursor_rejects_missing_row(client, db):
    await _room(db)

    response = await client.get(
        "/api/v1/conversations/1/messages",
        params={
            "cursor": _cursor(
                {"occurred_at": "2026-09-04T12:00:00+00:00", "id": 999}
            )
        },
        headers=_auth(1),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "cursor가 유효하지 않습니다."


async def test_compound_cursor_rejects_row_from_another_room(client, db):
    await _room(db)
    db.add_all(
        [
            Character(id=2, name="Other", handle="other"),
            MemberCharacter(id=2, member_id=1, character_id=2),
            ChattingRoom(
                id=2, member_character_id=2, member_id=1, character_id=2
            ),
            ChattingHistory(
                id=9,
                chatting_room_id=2,
                sender_type="user",
                message_type="text",
                content="other-room",
                occurred_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
                created_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
            ),
        ]
    )
    await db.flush()

    response = await client.get(
        "/api/v1/conversations/1/messages",
        params={
            "cursor": _cursor(
                {"occurred_at": "2026-09-04T12:00:00+00:00", "id": 9}
            )
        },
        headers=_auth(1),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "cursor가 유효하지 않습니다."


async def test_compound_cursor_rejects_mismatched_logical_time(client, db):
    await _room(db)
    db.add(
        ChattingHistory(
            id=1,
            chatting_room_id=1,
            sender_type="user",
            message_type="text",
            content="cursor-row",
            occurred_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
            created_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
        )
    )
    await db.flush()

    response = await client.get(
        "/api/v1/conversations/1/messages",
        params={
            "cursor": _cursor(
                {"occurred_at": "2026-09-04T12:01:00+00:00", "id": 1}
            )
        },
        headers=_auth(1),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "cursor가 유효하지 않습니다."


async def test_compound_cursor_is_invalid_when_conversation_room_is_missing(
    client, db
):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, name="Vivian", handle="vivian_ai"))
    await db.flush()

    response = await client.get(
        "/api/v1/conversations/1/messages",
        params={
            "cursor": _cursor(
                {"occurred_at": "2026-09-04T12:00:00+00:00", "id": 1}
            )
        },
        headers=_auth(1),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "cursor가 유효하지 않습니다."


@pytest.mark.parametrize(
    "cursor_id",
    [True, False, 1.5, float("inf"), 0, -1, 2**63, "1"],
    ids=[
        "true",
        "false",
        "fractional",
        "infinity",
        "zero",
        "negative",
        "bigint-overflow",
        "numeric-string",
    ],
)
async def test_cursor_rejects_non_positive_bigint_id(client, db, cursor_id):
    await _room(db)

    response = await client.get(
        "/api/v1/conversations/1/messages",
        params={
            "cursor": _cursor(
                {
                    "occurred_at": "2026-09-04T12:00:00+00:00",
                    "id": cursor_id,
                }
            )
        },
        headers=_auth(1),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "cursor가 유효하지 않습니다."


async def test_legacy_cursor_must_reference_the_requested_room(client, db):
    await _room(db)
    db.add_all(
        [
            Character(id=2, name="Other", handle="other"),
            MemberCharacter(id=2, member_id=1, character_id=2),
            ChattingRoom(
                id=2, member_character_id=2, member_id=1, character_id=2
            ),
        ]
    )
    db.add(
        ChattingHistory(
            id=9,
            chatting_room_id=2,
            sender_type="user",
            message_type="text",
            content="other-room",
            occurred_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
            created_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
        )
    )
    await db.flush()

    response = await client.get(
        "/api/v1/conversations/1/messages",
        params={"cursor": _cursor({"id": 9})},
        headers=_auth(1),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "cursor가 유효하지 않습니다."


async def test_legacy_cursor_is_invalid_when_conversation_room_is_missing(client, db):
    db.add(Member(id=1, status="active"))
    db.add(Character(id=1, name="Vivian", handle="vivian_ai"))
    await db.flush()

    response = await client.get(
        "/api/v1/conversations/1/messages",
        params={"cursor": _cursor({"id": 999})},
        headers=_auth(1),
    )

    assert response.status_code == 400
    assert response.json()["detail"] == "cursor가 유효하지 않습니다."


@pytest.mark.usefixtures("finalization_runtime")
async def test_call_lifecycle_preserves_marker_occurrence(client, db, monkeypatch):
    _settle_remotely(monkeypatch)
    await _room(db)

    started = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))
    call_id = started.json()["call_id"]
    await _bind_call(db,call_id)
    ended = await client.post(f"/api/v1/calls/{call_id}/end", headers=_auth(1))

    call = await db.get(VideoChatting, call_id)
    markers = list(
        await db.scalars(
            select(ChattingHistory)
            .where(ChattingHistory.video_chatting_id == call_id)
            .order_by(ChattingHistory.id)
        )
    )
    assert started.status_code == 201
    assert ended.status_code == 200
    assert [marker.message_type for marker in markers] == ["call_start", "call_end"]
    assert markers[0].occurred_at == call.started_at
    assert markers[1].occurred_at == call.ended_at


def _settle_remotely(monkeypatch, *, passed: bool = True, run_id: str = "run-1") -> None:
    """통화 정산 스텁.

    ADR-0017 이후 성패의 정본은 chat-svc 판정 하나다 — 클라이언트가 보낸
    `mission_cleared` 는 읽지 않으므로, 단계를 올리는 통화 테스트는 저쪽 판정을 깔아야
    한다. 정산을 못 받으면 503 이다(통화는 열린 채로 남는다).
    """

    async def active_run(*args, **kwargs):
        return run_id

    async def finalize_run(*args, **kwargs):
        return Settlement(passed=passed,run_id=run_id,stage_uid=UUID("11111111-1111-4111-8111-111111111111"))

    monkeypatch.setattr("app.services.character.chat_svc.active_run", active_run)
    monkeypatch.setattr("app.services.character.chat_svc.finalize_run", finalize_run)


@pytest.mark.usefixtures("finalization_runtime")
async def test_call_lifecycle_writes_markers(client, db, monkeypatch):
    _settle_remotely(monkeypatch)
    await _room(db)

    started = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))
    assert started.status_code == 201
    call_id = started.json()["call_id"]
    assert started.json()["status"] == "active"

    await _bind_call(db,call_id)
    ended = await client.post(f"/api/v1/calls/{call_id}/end", headers=_auth(1))
    assert ended.status_code == 200
    assert ended.json()["status"] == "ended"

    # 로그에 call_start / call_end 마커가 시간순으로 존재
    msgs = (await client.get("/api/v1/conversations/1/messages", headers=_auth(1))).json()["messages"]
    types = [m["message_type"] for m in msgs]
    assert "call_start" in types and "call_end" in types


@pytest.mark.usefixtures("finalization_runtime")
async def test_call_responses_carry_free_chat_turn_count(client, db, monkeypatch):
    """통화 시작·종료 응답에 누적 턴이 실린다 — 앱의 관계도 표시값.

    누적의 정본은 chat-svc run 원장이고 라우트는 journey 에서 읽어 온 값을 싣는다.
    이 테스트는 라우트가 어떤 uid·누구의 journey 을 읽는지(배선)만 본다. 카드 해석은
    test_chat_svc.py 가, 못 읽은 None 은 기존 통화 테스트가 이미 본다.
    """
    _settle_remotely(monkeypatch)
    await _room(db)
    asked = []

    async def turn_count(chat, member_id, character_uid):
        asked.append((member_id, character_uid))
        return 7

    monkeypatch.setattr("app.api.routes.conversations.free_chat_turn_count", turn_count)

    started = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))
    assert started.status_code == 201
    call_id = started.json()["call_id"]
    assert started.json()["turn_count"] == 7

    await _bind_call(db, call_id)
    ended = await client.post(f"/api/v1/calls/{call_id}/end", headers=_auth(1))
    assert ended.status_code == 200
    assert ended.json()["turn_count"] == 7
    character_uid = await db.scalar(
        select(Character.character_uid).where(Character.id == 1)
    )
    assert asked == [(1, character_uid), (1, character_uid)]


async def test_abandon_call_persists_exact_run_cleanup_without_settlement(
    client, db, monkeypatch
):
    await _room(db)
    character = await db.get(Character, 1)
    call = VideoChatting(
        id=7,
        member_character_id=1,
        member_id=1,
        character_id=1,
        status="active",
        started_at=datetime.now(timezone.utc),
    )
    db.add(call)
    await db.flush()
    closed: list[tuple[int, str]] = []

    async def active_run(chat, member_id, character_uid):
        return "run-1"

    async def close_run_on_exit(chat, member_id, run_id):
        closed.append((member_id, run_id))
        return True

    monkeypatch.setattr("app.services.character.chat_svc.active_run", active_run)
    monkeypatch.setattr(
        "app.services.character.chat_svc.close_run_on_exit", close_run_on_exit
    )

    await _bind_call(db,7)
    response = await client.post("/api/v1/calls/7/abandon", headers=_auth(1))

    assert response.status_code == 204
    assert closed == []
    from app.models import ChatRunFinalization

    job = await db.get(ChatRunFinalization, "run-1")
    assert job.close_without_settlement and job.state == "pending"
    await db.refresh(call)
    assert call.status == "ended"
    assert call.mission_cleared is None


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


async def test_conversations_list_uses_account_language(client, db):
    await _room(db, locale="hi")
    db.add(CharacterProfileCard(character_id=1, locale="hi", name="विवियन"))
    await db.flush()

    response = await client.get("/api/v1/conversations", headers=_auth(1))
    assert response.status_code == 200
    assert response.json()["conversations"][0]["character_name"] == "विवियन"


async def test_conversations_preview_uses_latest_occurrence_time(client, db):
    await _room(db)
    db.add_all(
        [
            ChattingHistory(
                id=1,
                chatting_room_id=1,
                sender_type="character",
                message_type="text",
                content="logical-latest",
                occurred_at=datetime(2026, 9, 4, 12, 1, tzinfo=timezone.utc),
                created_at=datetime(2026, 9, 4, 12, 0, tzinfo=timezone.utc),
            ),
            ChattingHistory(
                id=2,
                chatting_room_id=1,
                sender_type="character",
                message_type="text",
                content="inserted-latest",
                occurred_at=datetime(2026, 9, 4, 11, 59, tzinfo=timezone.utc),
                created_at=datetime(2026, 9, 4, 12, 2, tzinfo=timezone.utc),
            ),
        ]
    )
    await db.flush()

    response = await client.get("/api/v1/conversations", headers=_auth(1))

    assert response.status_code == 200
    conversation = response.json()["conversations"][0]
    assert conversation["preview"] == "logical-latest"
    assert conversation["last_message_at"] == "2026-09-04T12:01:00Z"


async def test_messages_requires_auth(client, db):
    await _room(db)
    r = await client.get("/api/v1/conversations/1/messages")
    assert r.status_code == 401


async def test_conversations_urgent_flag(client, db):
    await _room(db)
    db.add(VideoChatting(id=5, member_character_id=1, member_id=1, character_id=1, status="requested"))
    await db.flush()
    r = await client.get("/api/v1/conversations", headers=_auth(1))
    assert r.json()["conversations"][0]["urgent"] is True


async def test_messages_recent_first_with_cursor(client, db):
    await _room(db)
    for i in range(1, 4):  # id 1,2,3, created_at 12:00,12:01,12:02
        db.add(ChattingHistory(id=i, chatting_room_id=1, sender_type="user", message_type="text",
                               content=f"m{i}", created_at=datetime(2026, 7, 8, 12, i - 1, tzinfo=timezone.utc)))
    await db.flush()
    # 최근 2개를 오름차순으로: m2, m3
    r = (await client.get("/api/v1/conversations/1/messages?limit=2", headers=_auth(1))).json()
    assert [m["content"] for m in r["messages"]] == ["m2", "m3"]
    assert r["next_cursor"]
    # 커서로 더 과거: m1
    r2 = (await client.get(f"/api/v1/conversations/1/messages?limit=2&cursor={r['next_cursor']}", headers=_auth(1))).json()
    assert [m["content"] for m in r2["messages"]] == ["m1"]


async def test_double_start_reuses_active_call(client, db):
    await _room(db)
    c1 = (await client.post("/api/v1/conversations/1/calls", headers=_auth(1))).json()["call_id"]
    c2 = (await client.post("/api/v1/conversations/1/calls", headers=_auth(1))).json()["call_id"]
    assert c1 == c2  # 중복 생성 안 함
    msgs = (await client.get("/api/v1/conversations/1/messages", headers=_auth(1))).json()["messages"]
    assert [m["message_type"] for m in msgs].count("call_start") == 1  # 마커 1개만

async def test_start_call_creates_missing_relationship_and_room(client, db):
    db.add(Member(id=2, status="active"))
    db.add(Character(id=2, name="No Room", handle="no_room"))
    await db.flush()

    started = await client.post("/api/v1/conversations/2/calls", headers=_auth(2))

    assert started.status_code == 201
    pair = await db.scalar(
        select(MemberCharacter).where(
            MemberCharacter.member_id == 2,
            MemberCharacter.character_id == 2,
        )
    )
    room = await db.scalar(
        select(ChattingRoom).where(
            ChattingRoom.member_id == 2,
            ChattingRoom.character_id == 2,
        )
    )
    assert pair is not None
    assert room is not None
    assert room.member_character_id == pair.id


@pytest.mark.usefixtures("finalization_runtime")
async def test_successful_end_advances_stage_and_retry_is_idempotent(
    request_scoped_client, db, db_session_factory, monkeypatch, add_call_stage_catalog
):
    await _room(db)
    await add_call_stage_catalog(1)
    await db.commit()

    _settle_remotely(monkeypatch)

    started = await request_scoped_client.post(
        "/api/v1/conversations/1/calls", headers=_auth(1)
    )
    assert started.json()["mission_stage"] == 1
    call_id = started.json()["call_id"]
    await _bind_call(db,call_id)
    body = {"mission_cleared": True}

    ended = await request_scoped_client.post(
        f"/api/v1/calls/{call_id}/end", headers=_auth(1), json=body
    )

    assert ended.status_code == 200
    assert ended.json()["mission_stage"] == 1
    assert ended.json()["mission_cleared"] is True
    assert ended.json()["stage"] == 1
    async with db_session_factory() as verification_db:
        pair = await verification_db.scalar(
            select(MemberCharacter).where(
                MemberCharacter.member_id == 1,
                MemberCharacter.character_id == 1,
            )
        )
    assert pair is not None
    assert pair.cleared_stage_count == 1
    profile = await request_scoped_client.get(
        "/api/v1/characters/1", headers=_auth(1)
    )
    assert profile.status_code == 200
    detail = profile.json()
    assert detail["stage"] == 1
    assert [
        item["index"] for item in detail["stages"] if item["unlocked"]
    ] == [1, 2]
    assert detail["available_stages"] == [1, 2]

    repeated = await request_scoped_client.post(
        f"/api/v1/calls/{call_id}/end", headers=_auth(1), json=body
    )

    assert repeated.status_code == 200
    assert repeated.json()["stage"] == 1
    async with db_session_factory() as verification_db:
        pair_after_retry = await verification_db.scalar(
            select(MemberCharacter).where(
                MemberCharacter.member_id == 1,
                MemberCharacter.character_id == 1,
            )
        )
    assert pair_after_retry is not None
    assert pair_after_retry.cleared_stage_count == 1


@pytest.mark.usefixtures("finalization_runtime")
async def test_retry_after_end_creates_new_call_for_next_stage(client, db, monkeypatch):
    await _room(db)

    _settle_remotely(monkeypatch)

    first = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))
    first_id = first.json()["call_id"]
    await _bind_call(db,first_id)
    await client.post(
        f"/api/v1/calls/{first_id}/end",
        headers=_auth(1),
        json={"mission_cleared": True},
    )

    second = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))

    assert second.status_code == 201
    assert second.json()["call_id"] != first_id
    assert second.json()["mission_stage"] == 2


async def test_chat_disabled_call_neither_delegates_nor_advances(client, db, monkeypatch):
    """채팅을 안 여는 캐릭터는 통화로도 관계가 오르지 않는다(ADR-0017).

    예전에는 클라이언트가 보낸 `mission_cleared` 를 그대로 믿고 단계를 올렸다. 성패의
    정본이 chat-svc 판정 하나가 되면서 그 폴백이 사라졌으므로, 판정할 주체가 없는
    캐릭터는 통화가 정상 종료돼도 진행이 그대로다. chat-svc 는 부르지 않는다.
    """
    await _room(db)
    character = await db.get(Character, 1)
    character.chat_enabled = False
    db.add(
        ChatStreamTurn(
            member_id=1,
            character_id=1,
            chatting_room_id=1,
            client_message_id="historical-client-message",
            user_message="historical message",
            chat_svc_run_id="historical-run",
        )
    )
    await db.flush()

    async def unexpected_remote(*args, **kwargs):  # noqa: ARG001
        raise AssertionError("chat_enabled=False 캐릭터는 chat-svc 를 부르지 않는다")

    monkeypatch.setattr("app.services.character.chat_svc.active_run", unexpected_remote)
    monkeypatch.setattr("app.services.character.chat_svc.finalize_run", unexpected_remote)

    started = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))
    call_id = started.json()["call_id"]
    ended = await client.post(
        f"/api/v1/calls/{call_id}/end",
        headers=_auth(1),
        json={"mission_cleared": True},
    )

    assert ended.status_code == 200
    # 클라이언트가 True 를 보냈어도 판정으로 승격되지 않는다.
    assert ended.json()["mission_cleared"] is None
    assert ended.json()["stage"] == 0
    pair = await db.get(MemberCharacter, 1)
    assert pair.cleared_stage_count == 0
    call = await db.get(VideoChatting, call_id)
    await db.refresh(call)
    markers = list(await db.scalars(select(ChattingHistory).where(
        ChattingHistory.video_chatting_id == call_id, ChattingHistory.message_type == "call_end",
    )))
    assert call.status == "ended" and len(markers) == 1
    assert markers[0].occurred_at.replace(tzinfo=timezone.utc) == call.ended_at.replace(tzinfo=timezone.utc)


@pytest.mark.usefixtures("finalization_runtime")
async def test_delegated_end_requires_server_settlement_and_can_retry(
    client, db, monkeypatch
):
    await _room(db)
    character = await db.get(Character, 1)
    await db.flush()

    journey_calls = []

    async def no_remote_result(chat, member_id, character_uid):
        journey_calls.append((member_id, character_uid))
        return None

    monkeypatch.setattr("app.services.character.chat_svc.active_run", no_remote_result)

    started = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))
    # 통화를 열 때 chat-svc 에 단계를 묻지 않는다 — 진행의 정본이 이쪽이다(ADR-0017).
    assert journey_calls == []

    call_id = started.json()["call_id"]
    await _bind_call(db, call_id)
    unavailable = await client.post(
        f"/api/v1/calls/{call_id}/end",
        headers=_auth(1),
        json={"mission_cleared": True},
    )

    assert unavailable.status_code == 503
    assert unavailable.json()["detail"]["code"] == "CHAT_SETTLEMENT_UNAVAILABLE"
    call = await db.get(VideoChatting, call_id)
    assert call.status == "active"
    assert call.ended_at is None
    assert call.mission_cleared is None
    pair = await db.get(MemberCharacter, 1)
    assert pair.cleared_stage_count == 0
    call_end = await db.scalar(
        select(ChattingHistory)
        .where(ChattingHistory.video_chatting_id == call_id)
        .where(ChattingHistory.message_type == "call_end")
    )
    assert call_end is None

    async def active_run(chat, member_id, character_uid):
        assert (member_id, character_uid) == (1, character.character_uid)
        return "run-1"

    async def settled(*args, **kwargs):
        return Settlement(passed=True,run_id="run-1",stage_uid=UUID("11111111-1111-4111-8111-111111111111"))

    monkeypatch.setattr("app.services.character.chat_svc.active_run", active_run)
    monkeypatch.setattr("app.services.character.chat_svc.finalize_run", settled)
    await _bind_call(db,call_id)
    retried = await client.post(
        f"/api/v1/calls/{call_id}/end",
        headers=_auth(1),
        json={"mission_cleared": False},
    )

    assert retried.status_code == 200
    assert retried.json()["status"] == "ended"
    assert retried.json()["mission_cleared"] is True
    assert retried.json()["stage"] == 1


async def _bind_call(db,call_id):
    from app.services.conversation.finalization import bind_call_run
    from app.services.conversation.finalization_types import RunIdentity

    await bind_call_run(
        db,
        call_id=call_id,
        identity=RunIdentity(
            "run-1", 1, 1, UUID("11111111-1111-4111-8111-111111111111")
        ),
    )
    await db.commit()


@pytest.mark.parametrize("job_state", ["pending", "idle"])
async def test_ended_delegated_call_with_unjudged_cleanup_does_not_return_verdict(
    client, db, job_state
):
    from app.models import CallFinalizationIntent, ChatRunFinalization

    await _room(db)
    call = VideoChatting(
        id=77,
        member_character_id=1,
        member_id=1,
        character_id=1,
        status="active",
        started_at=datetime.now(timezone.utc),
    )
    db.add(call)
    await db.flush()
    await _bind_call(db, call.id)
    call.status = "ended"
    call.ended_at = datetime.now(timezone.utc)
    job = await db.get(ChatRunFinalization, "run-1")
    job.close_without_settlement = True
    job.state = job_state
    await db.flush()
    response = await client.post("/api/v1/calls/77/end", headers=_auth(1), json={})
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "CHAT_SETTLEMENT_UNAVAILABLE"
    assert (await db.get(CallFinalizationIntent, call.id)).end_requested_at is None


async def test_auto_pass_then_abandon_does_not_project_partial_end_result(client, db):
    from app.models import CallFinalizationIntent, ChatRunFinalization
    from app.services.conversation import finalization as f

    await _room(db)
    call = VideoChatting(
        id=78,
        member_character_id=1,
        member_id=1,
        character_id=1,
        status="active",
        started_at=datetime.now(timezone.utc),
    )
    db.add(call)
    await db.flush()
    await _bind_call(db, call.id)
    await f.request_run(db, run_id="run-1", turn_no=15)
    claim = await f.claim_due(db, now=datetime.now(timezone.utc), lease_seconds=90)
    await f.ingest_settlement(
        db,
        claim=claim,
        remote=Settlement(
            True,
            reason_codes=("GOOD",),
            run_id="run-1",
            stage_uid=claim.identity.stage_uid,
        ),
        now=datetime.now(timezone.utc),
    )
    assert (await db.get(ChatRunFinalization, "run-1")).state == "succeeded"
    assert (
        await client.post("/api/v1/calls/78/abandon", headers=_auth(1))
    ).status_code == 204
    response = await client.post("/api/v1/calls/78/end", headers=_auth(1), json={})
    assert response.status_code == 503
    assert (await db.get(CallFinalizationIntent, call.id)).end_requested_at is None
    await db.refresh(call)
    assert call.mission_cleared is None


async def test_start_call_marks_resumed_only_when_run_has_user_turns(
    client, db, monkeypatch
):
    """재진입은 같은 call_id 다. `resumed` 는 run 에 사용자 발화가 있을 때만 true."""
    from app.services.character import chat_svc

    await _room(db)
    await db.commit()
    first = (await client.post("/api/v1/conversations/1/calls", headers=_auth(1))).json()
    assert first["resumed"] is False
    await _bind_call(db, first["call_id"])

    snapshot = {"chapter": {"status": "ACTIVE", "turnLimit": 10}, "turn": {"used": 0, "remaining": 10}}

    async def read(chat, member_id, run_id):
        return chat_svc.liveness_of(snapshot)

    monkeypatch.setattr(chat_svc, "run_liveness", read)
    # 오프닝만 듣고 나간 판 — 같은 통화지만 이어하기는 아니다.
    again = (await client.post("/api/v1/conversations/1/calls", headers=_auth(1))).json()
    assert again["call_id"] == first["call_id"] and again["resumed"] is False

    snapshot["turn"] = {"used": 4, "remaining": 6}
    resumed = (await client.post("/api/v1/conversations/1/calls", headers=_auth(1)))
    assert resumed.status_code == 201
    assert resumed.json()["call_id"] == first["call_id"]
    assert resumed.json()["resumed"] is True



async def test_leave_route_returns_204_and_marker_shows_in_timeline(client, db):
    await _room(db)
    await db.commit()
    started = (await client.post("/api/v1/conversations/1/calls", headers=_auth(1))).json()
    call_id = started["call_id"]

    left = await client.post(f"/api/v1/calls/{call_id}/leave", headers=_auth(1))
    assert left.status_code == 204

    # 남의 통화는 조용히 무시한다 — 존재 여부도 새지 않는다.
    db.add(Member(id=3, status="active"))
    await db.commit()
    foreign = await client.post(f"/api/v1/calls/{call_id}/leave", headers=_auth(3))
    assert foreign.status_code == 204

    msgs = (await client.get("/api/v1/conversations/1/messages", headers=_auth(1))).json()["messages"]
    leaves = [m for m in msgs if m["message_type"] == "call_leave"]
    assert len(leaves) == 1
    assert leaves[0]["role"] == "system" and leaves[0]["call_id"] == call_id
    # 통화는 여전히 열려 있다 — 다시 들어가면 같은 판이다.
    again = (await client.post("/api/v1/conversations/1/calls", headers=_auth(1))).json()
    assert again["call_id"] == call_id


async def test_leave_requires_auth(client):
    assert (await client.post("/api/v1/calls/1/leave")).status_code == 401



def _run_snapshot(**overrides):
    body = {
        "runId": "run-1",
        "chapter": {"status": "ACTIVE", "turnLimit": 10},
        "turn": {"used": 1, "remaining": 9},
        "messages": [
            {"turnNo": 0, "role": "character", "text": "안녕하세요, 반가워요."},
            {"turnNo": 1, "role": "user", "text": "안녕하세요"},
            {"turnNo": 1, "role": "character", "text": "오늘 어떻게 오셨어요?"},
            {"turnNo": 1, "role": "system", "text": "무시할 행"},
        ],
    }
    body.update(overrides)
    return body


async def test_get_call_returns_session_transcript_for_active_call(client, db, monkeypatch):
    from app.services.character import chat_svc

    await _room(db)
    await db.commit()
    call_id = (await client.post("/api/v1/conversations/1/calls", headers=_auth(1))).json()["call_id"]
    await _bind_call(db, call_id)
    body = _run_snapshot()

    async def read(chat, member_id, run_id):
        assert (member_id, run_id) == (1, "run-1")
        return chat_svc.liveness_of(body)

    monkeypatch.setattr(chat_svc, "run_liveness", read)
    res = await client.get(f"/api/v1/calls/{call_id}", headers=_auth(1))
    assert res.status_code == 200
    payload = res.json()
    assert payload["call_id"] == call_id and payload["status"] == "active"
    assert "resumed" not in payload
    session = payload["session"]
    assert session["run_status"] == "ACTIVE"
    assert (session["turns_used"], session["turns_remaining"], session["turn_limit"]) == (1, 9, 10)
    assert session["messages"] == [
        {"turn_no": 0, "role": "character", "text": "안녕하세요, 반가워요."},
        {"turn_no": 1, "role": "user", "text": "안녕하세요"},
        {"turn_no": 1, "role": "character", "text": "오늘 어떻게 오셨어요?"},
    ]


async def test_get_call_carries_run_affinity_for_resume_gauge(client, db, monkeypatch):
    """다시 들어온 통화 화면이 호감도를 0 이 아니라 이 판의 점수로 그리게 한다."""
    from app.services.character import chat_svc

    await _room(db)
    await db.commit()
    call_id = (await client.post("/api/v1/conversations/1/calls", headers=_auth(1))).json()["call_id"]
    await _bind_call(db, call_id)
    body = _run_snapshot(affinity={
        "score": 34, "target": 60, "rulesVersion": "v1",
        "categoryTotals": {},
        "lastTurn": {"turnNo": 6, "turnTotal": 5, "topCategory": "empathy", "gains": [], "penalty": 0},
    })

    async def read(chat, member_id, run_id):
        return chat_svc.liveness_of(body)

    monkeypatch.setattr(chat_svc, "run_liveness", read)
    session = (await client.get(f"/api/v1/calls/{call_id}", headers=_auth(1))).json()["session"]
    assert session["affinity"] == {
        "score": 34, "target": 60, "last_turn_no": 6, "last_turn_total": 5, "top_category": "empathy",
    }

    # 블록이 없거나 모양이 어긋나면 null 이고 전사는 그대로다.
    for broken in (None, {"score": "34", "target": 60}, {"score": 3, "target": 0}):
        body = _run_snapshot(affinity=broken)
        session = (await client.get(f"/api/v1/calls/{call_id}", headers=_auth(1))).json()["session"]
        assert session["affinity"] is None
        assert len(session["messages"]) == 3


async def test_get_call_is_owner_scoped(client, db):
    await _room(db)
    db.add(Member(id=3, status="active"))
    await db.commit()
    call_id = (await client.post("/api/v1/conversations/1/calls", headers=_auth(1))).json()["call_id"]
    assert (await client.get(f"/api/v1/calls/{call_id}", headers=_auth(3))).status_code == 404
    assert (await client.get("/api/v1/calls/999999", headers=_auth(1))).status_code == 404


async def test_get_call_without_run_or_with_unreachable_chat_svc_has_null_session(
    client, db, monkeypatch
):
    from app.services.character import chat_svc

    await _room(db)
    await db.commit()
    call_id = (await client.post("/api/v1/conversations/1/calls", headers=_auth(1))).json()["call_id"]
    res = await client.get(f"/api/v1/calls/{call_id}", headers=_auth(1))
    assert res.status_code == 200 and res.json()["session"] is None

    await _bind_call(db, call_id)

    async def unreachable(chat, member_id, run_id):
        return chat_svc.liveness_of(None)

    monkeypatch.setattr(chat_svc, "run_liveness", unreachable)
    res = await client.get(f"/api/v1/calls/{call_id}", headers=_auth(1))
    assert res.status_code == 200 and res.json()["session"] is None


@pytest.mark.usefixtures("finalization_runtime")
async def test_get_call_after_end_returns_settlement_and_transcript(
    request_scoped_client, db, monkeypatch, add_call_stage_catalog
):
    from app.services.character import chat_svc

    await _room(db)
    await add_call_stage_catalog(1)
    await db.commit()
    _settle_remotely(monkeypatch)
    call_id = (
        await request_scoped_client.post("/api/v1/conversations/1/calls", headers=_auth(1))
    ).json()["call_id"]
    await _bind_call(db, call_id)
    ended = await request_scoped_client.post(
        f"/api/v1/calls/{call_id}/end", headers=_auth(1), json={}
    )
    assert ended.status_code == 200

    body = _run_snapshot(chapter={"status": "COMPLETED", "turnLimit": 10}, turn={"used": 10, "remaining": 0})

    async def read(chat, member_id, run_id):
        return chat_svc.liveness_of(body)

    monkeypatch.setattr(chat_svc, "run_liveness", read)
    res = await request_scoped_client.get(f"/api/v1/calls/{call_id}", headers=_auth(1))
    assert res.status_code == 200
    payload = res.json()
    assert payload["status"] == "ended" and payload["mission_cleared"] is True
    assert payload["stage"] == ended.json()["stage"]
    assert payload["reason_codes"] == ended.json()["reason_codes"]
    assert payload["session"]["run_status"] == "COMPLETED"
    assert len(payload["session"]["messages"]) == 3



async def test_conversations_list_exposes_active_call_for_resume(client, db):
    await _room(db)
    await db.commit()
    before = (await client.get("/api/v1/conversations", headers=_auth(1))).json()["conversations"]
    assert before[0]["active_call"] is None

    started = (await client.post("/api/v1/conversations/1/calls", headers=_auth(1))).json()
    rows = (await client.get("/api/v1/conversations", headers=_auth(1))).json()["conversations"]
    active = rows[0]["active_call"]
    assert active["call_id"] == started["call_id"]
    assert active["mission_stage"] == started["mission_stage"]
    assert active["started_at"] is not None

    call = await db.get(VideoChatting, started["call_id"])
    call.status = "ended"
    await db.commit()
    rows = (await client.get("/api/v1/conversations", headers=_auth(1))).json()["conversations"]
    assert rows[0]["active_call"] is None

# ---------------- 통화 시작의 언어별 Voice 게이트(ADR-0025) ----------------
@pytest.mark.parametrize("locale", ["en", "hi"])
async def test_call_start_rejects_when_the_member_language_has_no_voice(client, db, locale):
    await _room(db, locale=locale, voice_languages=("ko",))

    response = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "VOICE_LANGUAGE_NOT_AVAILABLE",
        "retryable": False,
        "locale": locale,
        "available": ["ko"],
    }
    # 통화 행을 만들기 전에 거절한다 — 첫 턴에서 터지는 통화를 남기지 않는다.
    assert await db.scalar(select(VideoChatting)) is None


@pytest.mark.parametrize("locale", ["en", "hi"])
async def test_call_start_opens_when_the_member_language_has_a_voice(client, db, locale):
    await _room(db, locale=locale, voice_languages=("ko", locale))

    response = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))

    assert response.status_code == 201


async def test_call_start_ignores_voices_for_characters_not_delegated_to_chat(client, db):
    """chat-svc 에 위임하지 않는 캐릭터는 voice-svc 를 쓰지 않으므로 묶음이 없어도 통화가 열린다."""
    await _room(db, locale="en", voice_languages=("ko",))
    character = await db.get(Character, 1)
    character.chat_enabled = False
    await db.flush()

    response = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))

    assert response.status_code == 201


# ---------------- 통화 시작의 언어별 대화 콘텐츠 게이트 ----------------
def _catalog(monkeypatch, response):
    import httpx

    seen = []

    class Rest:
        configured = True
        character_path = staticmethod(chat_svc.ChatSvcRest.character_path)

        async def get(self, path, **kwargs):
            seen.append(path)
            return None if response is None else httpx.Response(response[0], **response[1])

    from app.main import app

    monkeypatch.setattr(app.state.clients, "chat", same_chat(Rest()))
    return seen


async def test_call_start_rejects_when_the_character_has_no_content_in_that_language(
    client, db, monkeypatch
):
    await _room(db, locale="en", voice_languages=("ko", "en"))
    seen = _catalog(monkeypatch, (200, {"json": {"availableLocales": ["ko"]}}))

    response = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))

    # 목소리가 없을 때와 같은 코드다. `available` 은 Voice 와 콘텐츠가 다 있는 언어다.
    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "VOICE_LANGUAGE_NOT_AVAILABLE",
        "retryable": False,
        "locale": "en",
        "available": ["ko"],
    }
    assert seen and seen[0].startswith("/v1/characters/")
    # 통화 행을 만들기 전에 거절한다 — 과금도, 열리지 않을 세션 요청도 남기지 않는다.
    assert await db.scalar(select(VideoChatting)) is None


async def test_profile_lists_call_locales_so_the_app_can_warn_before_the_call(
    client, db, monkeypatch
):
    """통화 화면에 들어가기 전에 앱이 막을 수 있게 프로필이 같은 목록을 준다."""
    await _room(db, locale="en", voice_languages=("ko", "en", "ja"))
    character = await db.get(Character, 1)
    character.character_uid = UUID("0b77d66e-0000-4000-8000-000000000001")
    await db.flush()
    _catalog(monkeypatch, (200, {"json": {"availableLocales": ["ko", "ja"]}}))

    profile = await client.get("/api/v1/characters/1", headers=_auth(1))

    assert profile.json()["call_locales"] == ["ja", "ko"]
    character.chat_enabled = False
    await db.flush()
    profile = await client.get("/api/v1/characters/1", headers=_auth(1))
    assert profile.json()["call_locales"] is None


async def test_call_start_lists_only_languages_with_both_voice_and_content(
    client, db, monkeypatch
):
    """Voice 가 없는 언어로 걸어도 `available` 은 콘텐츠까지 있는 언어만 준다."""
    await _room(db, locale="hi", voice_languages=("ko", "en"))
    _catalog(monkeypatch, (200, {"json": {"availableLocales": ["ko", "hi"]}}))

    response = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))

    assert response.status_code == 409
    assert response.json()["detail"]["available"] == ["ko"]


@pytest.mark.parametrize("response", [
    (200, {"json": {"availableLocales": ["ko", "en"]}}),
    (503, {"json": {}}),
    None,
])
async def test_call_start_opens_when_content_exists_or_the_catalog_cannot_answer(
    client, db, monkeypatch, response
):
    """못 읽으면 막지 않는다 — 세션 워커가 chat-svc 의 거절을 받아 통화를 닫는다."""
    await _room(db, locale="en", voice_languages=("ko", "en"))
    _catalog(monkeypatch, response)

    created = await client.post("/api/v1/conversations/1/calls", headers=_auth(1))

    assert created.status_code == 201
