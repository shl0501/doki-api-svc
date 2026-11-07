"""커밋된 턴의 저장된 음성 재생 라우트.

소유권은 스트림 라우트와 같은 자리에서 확인하고, 바이트는 서명 URL 없이 이 요청이 직접
중계한다(ADR-0007 이 signed URL 을 미뤘다). 오프닝은 턴 0 을 커밋하므로 `committed_turn_no`
는 참·거짓이 아니라 `is None` 으로 본다.
"""

from __future__ import annotations

import httpx
import pytest
from sqlalchemy import BigInteger
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401
from app.api.routes import conversation_voice
from app.api.routes.conversation_stream import get_stream_member_id
from app.config import Settings
from app.db.base import Base
from app.main import create_app
from app.models.character.character import Character
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.services.conversation_voice.voice_assets import VoiceDeliveryClient
from tests.chat_clients import make_voice, stub_clients

MEMBER_ID = 42
OTHER_MEMBER_ID = 43
TURN_ID = "turn-voice-1"
RUN_ID = "run-voice-1"
ASSET_ID = "asset-aaaa"
WAV = b"RIFF....WAVEfmt "
BASE = f"/api/v1/conversations/luna/turns/{TURN_ID}/voice"


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(type_, compiler, **kw):  # noqa: ARG001
    return "INTEGER"


@pytest.fixture
async def maker():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await engine.dispose()


async def _seed(
    factory,
    *,
    member_id: int = MEMBER_ID,
    handle: str = "luna",
    committed_turn_no: int | None = 3,
    run_id: str | None = RUN_ID,
    turn_id: str = TURN_ID,
) -> None:
    async with factory() as session:
        member = await session.get(Member, member_id)
        if member is None:
            member = Member(id=member_id, nickname=f"owner-{member_id}")
            session.add(member)
        character = Character(name="캐릭터", handle=handle, chat_enabled=True)
        session.add(character)
        await session.flush()
        pair = MemberCharacter(member_id=member_id, character_id=character.id)
        session.add(pair)
        await session.flush()
        room = ChattingRoom(
            member_id=member_id,
            character_id=character.id,
            member_character_id=pair.id,
        )
        session.add(room)
        await session.flush()
        session.add(
            ChatStreamTurn(
                id=turn_id,
                member_id=member_id,
                character_id=character.id,
                chatting_room_id=room.id,
                client_message_id=f"client-{turn_id}",
                user_message="",
                chat_svc_run_id=run_id,
                status="completed",
                committed_turn_no=committed_turn_no,
            )
        )
        await session.commit()


def _settings(**overrides) -> Settings:
    values = {
        "voice_service_url": "http://voice.internal:8787",
        "voice_service_token": "product-token",
    }
    values.update(overrides)
    return Settings(**values)


def _delivery(*, seq: int = 0, status: str = "completed", stored: bool = True) -> dict:
    return {
        "delivery_id": f"delivery-{seq}",
        "kind": "utterance",
        "delivery_mode": "utterance",
        "status": status,
        "idempotency_key": f"idem-{seq}",
        "trace": {"run_id": RUN_ID, "turn_ref": "3", "seq": seq},
        "combined_asset_id": ASSET_ID if status == "completed" else None,
        "assets": (
            [
                {
                    "asset_id": ASSET_ID,
                    "source": "delivery_script",
                    "status": "stored" if stored else "reserved",
                    "content_type": "audio/wav",
                }
            ]
            if status == "completed"
            else []
        ),
    }


def _voice_app(monkeypatch, factory, responder, *, settings: Settings | None = None):
    """라우트 앱 + voice-svc 흉내 클라이언트. `calls` 로 나간 요청을 본다."""
    calls: list[httpx.Request] = []

    async def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        result = responder(request)
        if isinstance(result, Exception):
            raise result
        return result

    app = create_app()
    app.dependency_overrides[get_stream_member_id] = lambda: MEMBER_ID
    monkeypatch.setattr(conversation_voice, "AsyncSessionLocal", factory)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    app.state.clients = stub_clients(voice=VoiceDeliveryClient(client, settings or _settings()))
    return app, client, calls


async def _request(app, url: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://localhost"
    ) as client:
        return await client.get(url)


def _deliveries(*entries: dict) -> httpx.Response:
    return httpx.Response(200, json={"deliveries": list(entries)})


@pytest.mark.asyncio
async def test_manifest_lists_parts_for_committed_turn(monkeypatch, maker):
    await _seed(maker)
    app, client, calls = _voice_app(monkeypatch, maker, lambda r: _deliveries(_delivery()))
    async with client:
        response = await _request(app, BASE)

    assert response.status_code == 200, response.text
    assert response.json() == {
        "turn_no": 3,
        "parts": [{"seq": 0, "url": f"{BASE}/parts/0"}],
    }
    assert calls[0].url.params["run_id"] == RUN_ID
    assert calls[0].url.params["turn_ref"] == "3"


@pytest.mark.asyncio
async def test_manifest_serves_opening_turn_zero(monkeypatch, maker):
    await _seed(maker, committed_turn_no=0)
    app, client, calls = _voice_app(monkeypatch, maker, lambda r: _deliveries(_delivery()))
    async with client:
        response = await _request(app, BASE)

    assert response.status_code == 200, response.text
    assert response.json()["turn_no"] == 0
    assert calls[0].url.params["turn_ref"] == "0"


@pytest.mark.asyncio
async def test_manifest_lists_every_sentence_mode_part(monkeypatch, maker):
    await _seed(maker)
    body = _deliveries(_delivery(seq=1), _delivery(seq=0))
    app, client, _ = _voice_app(monkeypatch, maker, lambda r: body)
    async with client:
        response = await _request(app, BASE)

    assert [part["seq"] for part in response.json()["parts"]] == [0, 1]


@pytest.mark.asyncio
async def test_part_streams_wav_with_cache_and_turn_headers(monkeypatch, maker):
    await _seed(maker)

    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/content"):
            return httpx.Response(200, content=WAV)
        return _deliveries(_delivery())

    app, client, calls = _voice_app(monkeypatch, maker, responder)
    async with client:
        response = await _request(app, f"{BASE}/parts/0")

    assert response.status_code == 200, response.text
    assert response.content == WAV
    assert response.headers["content-type"] == "audio/wav"
    assert response.headers["cache-control"] == "private, max-age=3600"
    assert response.headers["x-chat-turn-id"] == TURN_ID
    assert calls[0].url.params["seq"] == "0"
    assert calls[1].url.path == f"/api/v1/tts/assets/{ASSET_ID}/content"


@pytest.mark.asyncio
async def test_turn_of_another_member_is_not_found(monkeypatch, maker):
    await _seed(maker, member_id=OTHER_MEMBER_ID)
    app, client, calls = _voice_app(monkeypatch, maker, lambda r: _deliveries(_delivery()))
    async with client:
        response = await _request(app, BASE)

    assert response.status_code == 404
    assert calls == []


@pytest.mark.asyncio
async def test_turn_of_another_character_is_not_found(monkeypatch, maker):
    await _seed(maker)
    await _seed(maker, handle="nova", turn_id="turn-voice-2")
    app, client, _ = _voice_app(monkeypatch, maker, lambda r: _deliveries(_delivery()))
    async with client:
        response = await _request(
            app, f"/api/v1/conversations/nova/turns/{TURN_ID}/voice"
        )

    assert response.status_code == 404


@pytest.mark.asyncio
async def test_uncommitted_turn_is_not_ready(monkeypatch, maker):
    await _seed(maker, committed_turn_no=None)
    app, client, calls = _voice_app(monkeypatch, maker, lambda r: _deliveries(_delivery()))
    async with client:
        response = await _request(app, BASE)

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "VOICE_TURN_NOT_READY"
    assert calls == []


@pytest.mark.asyncio
async def test_pending_delivery_is_retryable_not_ready(monkeypatch, maker):
    await _seed(maker)
    body = _deliveries(_delivery(status="rendering"))
    app, client, _ = _voice_app(monkeypatch, maker, lambda r: body)
    async with client:
        response = await _request(app, BASE)

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "VOICE_TURN_NOT_READY",
        "retryable": True,
    }


@pytest.mark.asyncio
async def test_turn_without_deliveries_is_not_found(monkeypatch, maker):
    await _seed(maker)
    app, client, _ = _voice_app(monkeypatch, maker, lambda r: _deliveries())
    async with client:
        response = await _request(app, BASE)

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "VOICE_TURN_NOT_FOUND"


@pytest.mark.asyncio
async def test_unconfigured_voice_service_is_unavailable(monkeypatch, maker):
    await _seed(maker)
    app, client, calls = _voice_app(
        monkeypatch,
        maker,
        lambda r: _deliveries(_delivery()),
        settings=_settings(voice_service_url=""),
    )
    async with client:
        response = await _request(app, BASE)

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "VOICE_REPLAY_UNAVAILABLE"
    assert calls == []


@pytest.mark.asyncio
async def test_transport_failure_is_retryable_unavailable(monkeypatch, maker):
    await _seed(maker)
    app, client, _ = _voice_app(
        monkeypatch, maker, lambda r: httpx.ConnectError("boom", request=r)
    )
    async with client:
        response = await _request(app, BASE)

    assert response.status_code == 503
    assert response.json()["detail"] == {
        "code": "VOICE_SERVICE_UNAVAILABLE",
        "retryable": True,
    }


@pytest.mark.asyncio
async def test_asset_not_stored_yet_is_retryable_not_ready(monkeypatch, maker):
    await _seed(maker)

    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/content"):
            return httpx.Response(409)
        return _deliveries(_delivery())

    app, client, _ = _voice_app(monkeypatch, maker, responder)
    async with client:
        response = await _request(app, f"{BASE}/parts/0")

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "VOICE_TURN_NOT_READY",
        "retryable": True,
    }


@pytest.mark.asyncio
async def test_negative_part_seq_is_rejected(monkeypatch, maker):
    await _seed(maker)
    app, client, _ = _voice_app(monkeypatch, maker, lambda r: _deliveries(_delivery()))
    async with client:
        response = await _request(app, f"{BASE}/parts/-1")

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_without_credentials_the_route_is_unauthorized(monkeypatch, maker):
    await _seed(maker)
    monkeypatch.setattr(conversation_voice, "AsyncSessionLocal", maker)
    app = create_app()
    app.state.clients = stub_clients(voice=make_voice(settings=_settings()))

    response = await _request(app, BASE)

    assert response.status_code == 401
