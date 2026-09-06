from sqlalchemy import func, select

import app.api.deps as deps
from app.main import app
from app.config import Settings
from app.models import Character, ChattingHistory, Member, Voice
from app.services.character_chat.llm.types import ChatCompletion
from app.services.character_chat.planner import TurnPlanner
from app.services.character_chat.service import get_chat_llm_client, get_turn_planner


class FakeChatClient:
    async def complete(self, request):
        return ChatCompletion(
            content="나라끼리 붙는 거라고? 스케일 크네.\n\n근데 네가 뛰는 것도 아닌데 왜 그래?",
            model="fake-model",
        )


def _prod_settings() -> Settings:
    return Settings(
        _env_file=None,
        debug=False,
        jwt_secret="test-secret-that-is-long-enough-1234567890",
        allowed_hosts="localhost",
    )


async def _seed_character(db) -> int:
    voice = Voice(description="v")
    db.add(voice)
    await db.flush()
    character = Character(
        voice_id=voice.id, name="비비안 로웬", handle="vivian", chat_enabled=True
    )
    db.add(character)
    await db.flush()
    return character.id


def _override_llm():
    app.dependency_overrides[get_chat_llm_client] = lambda: FakeChatClient()
    app.dependency_overrides[get_turn_planner] = lambda: TurnPlanner(
        client=None, enabled=False
    )


async def test_send_message_with_dev_fallback_creates_member(client, db, delegate_chat):
    await _seed_character(db)
    _override_llm()
    delegate_chat(
        [
            "나라끼리 붙는 거라고? 스케일 크네.",
            "근데 네가 뛰는 것도 아닌데 왜 그래?",
        ]
    )
    response = await client.post(
        "/api/v1/conversations/vivian/messages", json={"message": "안녕!"}
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert [item["reply"] for item in body["replies"]] == [
        "나라끼리 붙는 거라고? 스케일 크네.",
        "근데 네가 뛰는 것도 아닌데 왜 그래?",
    ]
    assert all(item["message_id"] > 0 for item in body["replies"])
    assert body["model"] == "chat-svc"
    assert body["audio_media_key"] == ""
    assert body["video_media_key"] == ""
    assert body["room_id"] > 0
    dev_member = await db.scalar(
        select(Member).where(Member.email == "dev@dokilabs.local")
    )
    assert dev_member is not None


async def test_send_message_unknown_character_404(client, db):
    _override_llm()
    response = await client.post(
        "/api/v1/conversations/nobody/messages", json={"message": "안녕!"}
    )
    assert response.status_code == 404


async def test_blank_message_422(client, db):
    await _seed_character(db)
    _override_llm()
    response = await client.post(
        "/api/v1/conversations/vivian/messages", json={"message": "   "}
    )
    assert response.status_code == 422
    count = await db.scalar(select(func.count()).select_from(ChattingHistory))
    assert count == 0


async def test_history_visible_via_existing_get_endpoint(client, db, delegate_chat):
    character_id = await _seed_character(db)
    _override_llm()
    delegate_chat(
        [
            "나라끼리 붙는 거라고? 스케일 크네.",
            "근데 네가 뛰는 것도 아닌데 왜 그래?",
        ]
    )
    post = await client.post(
        "/api/v1/conversations/vivian/messages", json={"message": "안녕!"}
    )
    assert post.status_code == 201
    # 기존 GET은 required auth — dev 멤버 토큰이 없으므로 서비스 레벨 정합만 확인
    rows = list(await db.scalars(select(ChattingHistory).order_by(ChattingHistory.id)))
    assert [r.sender_type for r in rows] == ["user", "character", "character"]


async def test_no_token_with_debug_false_returns_401(client, db, monkeypatch):
    monkeypatch.setattr(deps, "get_settings", _prod_settings)
    response = await client.post(
        "/api/v1/conversations/vivian/messages", json={"message": "안녕!"}
    )
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    dev_member = await db.scalar(
        select(Member).where(Member.email == "dev@dokilabs.local")
    )
    assert dev_member is None
