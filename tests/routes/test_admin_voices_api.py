"""운영 API — voice-svc 에 발행된 목소리를 이름·묘사와 함께 옮긴다."""

import httpx
import pytest

from app.config import get_settings
from app.main import app
from app.services.conversation_voice.voice_assets import VoiceDeliveryClient

ADMIN_TOKEN = "admin-voices-test-token-0123456789"
ADMIN = {"X-Admin-Token": ADMIN_TOKEN}

VOICES = {
    "voices": [
        {
            "id": "072c5537-e0de-4ca7-b808-1e8110ef98ed",
            "name": "ko-F-1",
            "display_name": "따뜻한 여성",
            "description": "중간 높이의 따뜻하고 둥근 음색.",
            "language": "ko",
            "current_version": {
                "id": "966297c3-2731-4424-aad2-309b3c9743da",
                "version": 1,
                "baseline": {"provider_title": "ko-F-1", "provider_description": "20대 초반…"},
            },
            "emotions": [{"id": "e", "emotion": "neutral"}],
        },
        {
            "id": "61a12029-bc92-4753-97b5-1eb3c71b962c",
            "name": "1-ai",
            "language": "ko",
            "current_version": {"id": "v", "version": 2},
            "emotions": [],
        },
    ]
}


@pytest.fixture(autouse=True)
def admin_token(monkeypatch):
    monkeypatch.setattr(get_settings(), "admin_api_token", ADMIN_TOKEN, raising=False)


@pytest.fixture
def voice_svc(monkeypatch):
    """voice-svc 를 흉내 내는 전송 — 받은 요청을 남긴다."""
    settings = get_settings()
    monkeypatch.setattr(settings, "voice_service_url", "http://voice.test", raising=False)
    monkeypatch.setattr(settings, "voice_service_token", "product-token", raising=False)
    seen: list[httpx.Request] = []
    state = {"response": httpx.Response(200, json=VOICES)}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return state["response"]

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    monkeypatch.setattr(
        app.state, "voice_delivery_client", VoiceDeliveryClient(client, settings), raising=False
    )
    return seen, state


async def test_token_is_required(client, voice_svc):
    assert (await client.get("/api/v1/admin/voices")).status_code == 401
    assert (await client.get("/api/v1/admin/voices", headers={"X-Admin-Token": "nope"})).status_code == 401


async def test_voices_carry_the_service_and_fish_labels(client, voice_svc):
    seen, _ = voice_svc
    response = await client.get("/api/v1/admin/voices", headers=ADMIN)
    assert response.status_code == 200
    first, second = response.json()["voices"]
    assert first == {
        "id": "072c5537-e0de-4ca7-b808-1e8110ef98ed",
        "name": "ko-F-1",
        "display_name": "따뜻한 여성",
        "description": "중간 높이의 따뜻하고 둥근 음색.",
        "language": "ko",
        "version": 1,
        "provider_title": "ko-F-1",
        "provider_description": "20대 초반…",
    }
    # 옛 voice-svc·이름 없는 Voice 는 빈 칸으로 온다.
    assert second["display_name"] is None and second["provider_title"] is None
    assert seen[0].url.path == "/api/v1/voices"
    assert seen[0].headers["Authorization"] == "Bearer product-token"


async def test_voice_service_failure_is_503(client, voice_svc):
    _, state = voice_svc
    state["response"] = httpx.Response(502, json={"error": "down"})
    response = await client.get("/api/v1/admin/voices", headers=ADMIN)
    assert response.status_code == 503


async def test_unconfigured_voice_service_is_503(client, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "voice_service_url", "", raising=False)
    monkeypatch.setattr(app.state, "voice_delivery_client", None, raising=False)
    response = await client.get("/api/v1/admin/voices", headers=ADMIN)
    assert response.status_code == 503
