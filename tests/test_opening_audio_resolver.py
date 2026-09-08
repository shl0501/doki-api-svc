"""저작 오프닝 음성 해석 — voice-svc 오프닝 자산 UUID → CDN 주소.

계약: 어떤 실패도 오프닝을 깨지 않고 `None`(자막만) 으로 끝난다. 성공은 프로세스 수명 동안,
실패는 짧게 캐시하고, 같은 UUID 의 동시 요청은 한 번만 나간다.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app.config import Settings
from app.services.chat_stream.opening_audio import (
    OpeningAudioResolver,
    resolve_frame_audio,
)
from app.services.chat_stream.sse import normalize_public_frame
from app.services.chat_stream.types import (
    ParsedSSEFrame,
    RelayContractState,
    StreamOperationKind,
)

OPENING_ID = "3da9908e-7876-4fca-a515-dafd50a459af"
OBJECT_KEY = f"voice-svc/public/openings/{OPENING_ID}.mp3"


def _settings(**overrides) -> Settings:
    values = {
        "voice_service_url": "http://voice.internal:8787",
        "voice_service_token": "product-token",
        "cdn_base_url": "https://cdn.example.test",
    }
    values.update(overrides)
    return Settings(**values)


def _published(**overrides) -> dict:
    body = {
        "opening_id": OPENING_ID,
        "character_ref": "2",
        "label": "stage-1",
        "object_key": OBJECT_KEY,
        "content_type": "audio/mpeg",
        "bytes": 123456,
        "sha256": None,
        "status": "published",
        "published_at": "2026-09-07T00:00:00Z",
        "retired_at": None,
    }
    body.update(overrides)
    return body


class _Voice:
    """voice-svc 흉내. `responder(request)` 가 응답을 만들고 요청은 `calls` 에 쌓인다."""

    def __init__(self, responder):
        self.calls: list[httpx.Request] = []
        self._responder = responder

    def client(self) -> httpx.AsyncClient:
        async def handle(request: httpx.Request) -> httpx.Response:
            self.calls.append(request)
            result = self._responder(request)
            if isinstance(result, Exception):
                raise result
            return result

        return httpx.AsyncClient(transport=httpx.MockTransport(handle))


@pytest.mark.asyncio
async def test_published_opening_resolves_to_cdn_url_and_sends_bearer(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    get_settings.cache_clear()
    voice = _Voice(lambda request: httpx.Response(200, json=_published()))
    try:
        async with voice.client() as client:
            resolver = OpeningAudioResolver(client, _settings())
            assert resolver.configured is True
            url = await resolver.public_url(OPENING_ID)
    finally:
        get_settings.cache_clear()

    assert url == f"https://cdn.example.test/{OBJECT_KEY}"
    assert len(voice.calls) == 1
    request = voice.calls[0]
    assert str(request.url) == f"http://voice.internal:8787/api/v1/openings/{OPENING_ID}"
    assert request.headers["Authorization"] == "Bearer product-token"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "responder",
    [
        lambda request: httpx.Response(404, json={"error": "opening not found"}),
        lambda request: httpx.Response(500, text="boom"),
        lambda request: httpx.ConnectTimeout("slow", request=request),
        lambda request: httpx.Response(200, text="not json"),
        lambda request: httpx.Response(200, json=["not", "an", "object"]),
        lambda request: httpx.Response(200, json=_published(status="retired")),
        # CDN 이 열지 않는 접두사 — voice-svc 가 잘못 답해도 403 주소를 앱에 내주지 않는다.
        lambda request: httpx.Response(
            200, json=_published(object_key=f"voice-svc/tts-assets/2026/09/07/{OPENING_ID}.mp3")
        ),
        lambda request: httpx.Response(200, json=_published(object_key=None)),
    ],
    ids=["404", "500", "timeout", "bad-json", "not-object", "retired", "private-key", "no-key"],
)
async def test_any_failure_degrades_to_none(monkeypatch, responder):
    from app.config import get_settings

    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    get_settings.cache_clear()
    voice = _Voice(responder)
    try:
        async with voice.client() as client:
            resolver = OpeningAudioResolver(client, _settings())
            assert await resolver.public_url(OPENING_ID) is None
    finally:
        get_settings.cache_clear()
    assert len(voice.calls) == 1


@pytest.mark.asyncio
async def test_success_is_cached_for_the_process_and_failure_briefly(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    get_settings.cache_clear()
    responses = [httpx.Response(404, json={}), httpx.Response(200, json=_published())]
    voice = _Voice(lambda request: responses.pop(0))
    try:
        async with voice.client() as client:
            resolver = OpeningAudioResolver(
                client, _settings(opening_audio_negative_cache_seconds=60.0)
            )
            assert await resolver.public_url(OPENING_ID) is None
            # 음성 캐시 안 — 다시 묻지 않는다.
            assert await resolver.public_url(OPENING_ID) is None
            assert len(voice.calls) == 1

            resolver._negative_until.clear()
            assert await resolver.public_url(OPENING_ID) == f"https://cdn.example.test/{OBJECT_KEY}"
            # 양성 캐시 — UUID 는 불변이라 다시 묻지 않는다.
            assert await resolver.public_url(OPENING_ID) == f"https://cdn.example.test/{OBJECT_KEY}"
            assert len(voice.calls) == 2
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_concurrent_lookups_of_one_opening_make_a_single_request(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    get_settings.cache_clear()
    gate = asyncio.Event()
    calls = []

    async def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        await gate.wait()
        return httpx.Response(200, json=_published())

    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            resolver = OpeningAudioResolver(client, _settings())
            first = asyncio.create_task(resolver.public_url(OPENING_ID))
            second = asyncio.create_task(resolver.public_url(OPENING_ID))
            await asyncio.sleep(0)
            gate.set()
            assert await asyncio.gather(first, second) == [
                f"https://cdn.example.test/{OBJECT_KEY}",
                f"https://cdn.example.test/{OBJECT_KEY}",
            ]
    finally:
        get_settings.cache_clear()
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_unconfigured_resolver_never_touches_the_network():
    voice = _Voice(lambda request: httpx.Response(200, json=_published()))
    async with voice.client() as client:
        for settings in (
            _settings(voice_service_url=""),
            _settings(voice_service_token=""),
            _settings(voice_service_url="  ", voice_service_token=""),
        ):
            resolver = OpeningAudioResolver(client, settings)
            assert resolver.configured is False
            assert await resolver.public_url(OPENING_ID) is None
    assert voice.calls == []


@pytest.mark.asyncio
async def test_resolve_frame_audio_fills_audio_url_only_for_uuid_openings(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    get_settings.cache_clear()
    voice = _Voice(lambda request: httpx.Response(200, json=_published()))

    def opening_frame(audio_ref: str) -> ParsedSSEFrame:
        raw = (
            b'id: 7\nevent: output_ready\ndata: {"generationJobId":"gen_1","runId":"run_1",'
            b'"turnNo":0,"attempt":1,"executionMode":"inline",'
            b'"segments":[{"segmentId":"character-0","text":"hi"}],'
            b'"source":"pinned","openingAssetId":"' + audio_ref.encode() + b'"}\n\n'
        )
        import json

        return ParsedSSEFrame(
            raw=raw,
            event="output_ready",
            event_id=7,
            data=json.loads(raw.split(b"data: ", 1)[1]),
        )

    def state() -> RelayContractState:
        return RelayContractState(
            generation_job_id=None,
            attempt=0,
            execution_mode=None,
            last_event_id=0,
            operation_kind=StreamOperationKind.OPENING,
        )

    try:
        async with voice.client() as client:
            resolver = OpeningAudioResolver(client, _settings())

            uuid_frame = normalize_public_frame(opening_frame(OPENING_ID), state())
            assert b'"audioUrl":null' in uuid_frame.raw
            resolved = await resolve_frame_audio(uuid_frame, resolver, turn_id="t1")
            assert resolved.raw.endswith(
                b'"openingAssetId":"' + OPENING_ID.encode() + b'",'
                b'"audioUrl":"https://cdn.example.test/' + OBJECT_KEY.encode() + b'"}\n\n'
            )
            assert resolved.terminal is True and resolved.event_id == 7

            # 옛 키 모양(D2 이전 스냅샷)은 voice-svc 를 묻지 않고 audioUrl null 로 남는다.
            legacy = normalize_public_frame(
                opening_frame("api-svc/characters/2/openings/stage-1.mp3"), state()
            )
            assert await resolve_frame_audio(legacy, resolver) is legacy
            assert b'"audioUrl":null' in legacy.raw
            assert len(voice.calls) == 1
    finally:
        get_settings.cache_clear()


def test_resolves_the_canonical_opening_asset_id_name(monkeypatch):
    """chat-svc 의 새 이름 `openingAssetId` 로도 같은 해석을 한다 — 옛 이름 `audioRef` 는 더 읽지 않는다."""
    import json

    from app.config import get_settings

    monkeypatch.setenv("CDN_BASE_URL", "https://cdn.example.test")
    get_settings.cache_clear()
    voice = _Voice(lambda request: httpx.Response(200, json=_published()))
    raw = (
        b'id: 7\nevent: output_ready\ndata: {"generationJobId":"gen_1","runId":"run_1",'
        b'"turnNo":0,"attempt":1,"executionMode":"inline",'
        b'"segments":[{"segmentId":"character-0","text":"hi"}],'
        b'"source":"pinned","openingAssetId":"' + OPENING_ID.encode() + b'"}\n\n'
    )
    frame = ParsedSSEFrame(
        raw=raw,
        event="output_ready",
        event_id=7,
        data=json.loads(raw.split(b"data: ", 1)[1]),
    )
    state = RelayContractState(
        generation_job_id=None,
        attempt=0,
        execution_mode=None,
        last_event_id=0,
        operation_kind=StreamOperationKind.OPENING,
    )

    async def run() -> None:
        async with voice.client() as client:
            resolver = OpeningAudioResolver(client, _settings())
            normalized = normalize_public_frame(frame, state)
            assert (
                b'"openingAssetId":"' + OPENING_ID.encode() + b'","audioUrl":null'
            ) in normalized.raw
            resolved = await resolve_frame_audio(normalized, resolver, turn_id="t1")
            assert resolved.raw.endswith(
                b'"openingAssetId":"' + OPENING_ID.encode() + b'",'
                b'"audioUrl":"https://cdn.example.test/' + OBJECT_KEY.encode() + b'"}\n\n'
            )
            assert voice.calls[0].url.path == f"/api/v1/openings/{OPENING_ID}"

    try:
        asyncio.run(run())
    finally:
        get_settings.cache_clear()
