"""테스트용 chat-svc 클라이언트 묶음 (ADR-0035 X3).

운영과 같은 `ChatSvcClients` 를 만들되 전송만 `httpx.MockTransport` 로 바꾼다. 시한은
`app/clients.py` 와 같은 값을 싣는다 — 테스트가 클라이언트 시한을 단언할 수 있게.
`handler` 를 주지 않으면 모든 요청이 연결 실패로 끝난다(상대가 없는 것과 같다).
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from app.clients import CHAT_ASIDE_TIMEOUT_SECONDS, CHAT_RECOVERY_BATCH_TIMEOUT_SECONDS
from app.config import Settings, get_settings
from app.services.character.chat_svc_http import ChatSvcClients, ChatSvcRest
from app.services.conversation_voice.voice_assets import VoiceDeliveryClient

Handler = Callable[[httpx.Request], httpx.Response]


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("no chat-svc in tests", request=request)


def mock_client(handler: Handler | None = None, *, timeout=5.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.MockTransport(handler or _unreachable), timeout=timeout
    )


def make_chat(handler: Handler | None = None, *, settings: Settings | None = None) -> ChatSvcClients:
    s = settings or get_settings()
    transport = httpx.MockTransport(handler or _unreachable)

    def rest(timeout: float) -> ChatSvcRest:
        return ChatSvcRest(httpx.AsyncClient(transport=transport, timeout=timeout), s)

    return ChatSvcClients(
        lookup=rest(s.chat_svc_timeout_seconds),
        turn=rest(s.chat_svc_turn_timeout_seconds),
        aside=rest(CHAT_ASIDE_TIMEOUT_SECONDS),
        recovery=rest(CHAT_RECOVERY_BATCH_TIMEOUT_SECONDS),
    )


def make_voice(handler: Handler | None = None, *, settings: Settings | None = None) -> VoiceDeliveryClient:
    s = settings or get_settings()
    return VoiceDeliveryClient(mock_client(handler, timeout=s.voice_asset_timeout_seconds), s)


def same_chat(rest) -> ChatSvcClients:
    """시한별 네 자리에 같은 (가짜) 전송을 둔다 — 시한과 무관하게 호출만 보는 테스트용."""
    return ChatSvcClients(lookup=rest, turn=rest, aside=rest, recovery=rest)


def stub_clients(**fields):
    """`app.state.clients` 자리에 넣는 묶음. 테스트가 쓰는 칸만 채운다.

    lifespan 을 돌리지 않는 테스트(ASGITransport)용이다. 주지 않은 chat·voice 는 상대가
    없는 가짜이고 chat_stream 은 None 이다.
    """
    from types import SimpleNamespace

    fields.setdefault("chat", make_chat())
    fields.setdefault("chat_stream", None)
    fields.setdefault("voice", make_voice())
    return SimpleNamespace(**fields)


#: 공용 도우미가 꽂은 가짜 묶음. 도우미 안에서 가짜 전송을 만들고 호출은 테스트 본문이
#: 하는 파일에서만 쓴다 — 테스트가 진입점 역할을 대신하는 자리다.
_installed: list[ChatSvcClients] = []


def install_chat(monkeypatch, chat: ChatSvcClients) -> ChatSvcClients:
    monkeypatch.setattr(__import__(__name__, fromlist=["_installed"]), "_installed", [chat])
    return chat


def current_chat() -> ChatSvcClients:
    return _installed[0] if _installed else make_chat()
