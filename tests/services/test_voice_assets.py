"""voice-svc 배달 원장 조회 — 재생할 자산 고르기와 본문 읽기.

오프닝 리졸버와 달리 실패를 삼키지 않는다. 못 물어본 것은 `VoiceUnavailable` 로 올라가야
라우트가 503 을 내고 앱이 다시 시도한다.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app.config import Settings
from app.services.conversation_voice.voice_assets import (
    VoiceDeliveryClient,
    VoicePart,
    VoiceUnavailable,
)

RUN_ID = "run-9d1c"
TURN_REF = "3"
ASSET_A = "asset-aaaa"
ASSET_B = "asset-bbbb"


def _settings(**overrides) -> Settings:
    values = {
        "voice_service_url": "http://voice.internal:8787",
        "voice_service_token": "product-token",
    }
    values.update(overrides)
    return Settings(**values)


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


def _delivery(
    *,
    seq: int = 0,
    kind: str = "utterance",
    status: str = "completed",
    combined: str | None = ASSET_A,
    asset_status: str = "stored",
    delivery_id: str = "delivery-1",
) -> dict:
    assets = []
    if combined is not None:
        assets.append(
            {
                "asset_id": combined,
                "source": "delivery_script",
                "status": asset_status,
                "line_index": None,
                "format": "wav",
                "content_type": "audio/wav",
            }
        )
    return {
        "delivery_id": delivery_id,
        "kind": kind,
        "delivery_mode": "utterance",
        "status": status,
        "idempotency_key": f"idem-{delivery_id}",
        "trace": {
            "run_id": RUN_ID,
            "turn_ref": TURN_REF,
            "seq": seq,
            "character_uid": "c-1",
            "user_id": "u-1",
        },
        "combined_asset_id": combined,
        "assets": assets,
    }


def _deliveries(*entries: dict) -> httpx.Response:
    return httpx.Response(200, json={"deliveries": list(entries)})


@pytest.mark.asyncio
async def test_lookup_sends_expected_request_and_returns_stored_part():
    voice = _Voice(lambda request: _deliveries(_delivery()))
    async with voice.client() as client:
        delivery_client = VoiceDeliveryClient(client, _settings())
        assert delivery_client.configured is True
        lookup = await delivery_client.lookup(run_id=RUN_ID, turn_ref=TURN_REF)

    assert lookup.parts == (VoicePart(seq=0, asset_id=ASSET_A),)
    assert lookup.pending is False
    request = voice.calls[0]
    assert request.method == "GET"
    assert request.url.path == "/api/v1/tts/deliveries"
    assert dict(request.url.params) == {
        "run_id": RUN_ID,
        "turn_ref": TURN_REF,
        "limit": "100",
    }
    assert request.headers["Authorization"] == "Bearer product-token"


@pytest.mark.asyncio
async def test_lookup_propagates_request_id_and_seq_filter():
    from app.services.observability.request_context import (
        REQUEST_ID_HEADER,
        bind_request_id,
        unbind_request_id,
    )

    voice = _Voice(lambda request: _deliveries(_delivery(seq=2, combined=ASSET_B)))
    token = bind_request_id("req-77")
    try:
        async with voice.client() as client:
            delivery_client = VoiceDeliveryClient(client, _settings())
            lookup = await delivery_client.lookup(
                run_id=RUN_ID, turn_ref=TURN_REF, seq=2
            )
    finally:
        unbind_request_id(token)

    assert lookup.parts == (VoicePart(seq=2, asset_id=ASSET_B),)
    request = voice.calls[0]
    assert request.url.params["seq"] == "2"
    assert request.headers[REQUEST_ID_HEADER] == "req-77"


@pytest.mark.asyncio
async def test_lookup_ignores_script_kind_and_malformed_entries():
    body = _deliveries(
        _delivery(kind="script", combined="asset-script", delivery_id="d-script"),
        "not-a-dict",
        {"kind": "utterance", "status": "completed"},  # trace 없음
        {"kind": "utterance", "status": "completed", "trace": {"seq": "zero"}},
        _delivery(delivery_id="d-ok"),
    )
    voice = _Voice(lambda request: body)
    async with voice.client() as client:
        lookup = await VoiceDeliveryClient(client, _settings()).lookup(
            run_id=RUN_ID, turn_ref=TURN_REF
        )

    assert lookup.parts == (VoicePart(seq=0, asset_id=ASSET_A),)
    assert lookup.pending is False


@pytest.mark.asyncio
async def test_lookup_takes_newest_ready_delivery_per_seq():
    voice = _Voice(
        lambda request: _deliveries(
            _delivery(combined=ASSET_B, delivery_id="d-new"),
            _delivery(combined=ASSET_A, delivery_id="d-old"),
        )
    )
    async with voice.client() as client:
        lookup = await VoiceDeliveryClient(client, _settings()).lookup(
            run_id=RUN_ID, turn_ref=TURN_REF
        )

    assert lookup.parts == (VoicePart(seq=0, asset_id=ASSET_B),)


@pytest.mark.asyncio
@pytest.mark.parametrize("status_value", ["accepted", "rendering"])
async def test_lookup_reports_pending_for_unfinished_delivery(status_value):
    voice = _Voice(
        lambda request: _deliveries(_delivery(status=status_value, combined=None))
    )
    async with voice.client() as client:
        lookup = await VoiceDeliveryClient(client, _settings()).lookup(
            run_id=RUN_ID, turn_ref=TURN_REF
        )

    assert lookup.parts == ()
    assert lookup.pending is True


@pytest.mark.asyncio
async def test_lookup_reports_pending_when_completed_asset_not_stored():
    voice = _Voice(lambda request: _deliveries(_delivery(asset_status="reserved")))
    async with voice.client() as client:
        lookup = await VoiceDeliveryClient(client, _settings()).lookup(
            run_id=RUN_ID, turn_ref=TURN_REF
        )

    assert lookup.parts == ()
    assert lookup.pending is True


@pytest.mark.asyncio
async def test_lookup_ignores_failed_delivery_without_marking_pending():
    voice = _Voice(
        lambda request: _deliveries(_delivery(status="failed", combined=None))
    )
    async with voice.client() as client:
        lookup = await VoiceDeliveryClient(client, _settings()).lookup(
            run_id=RUN_ID, turn_ref=TURN_REF
        )

    assert lookup.parts == ()
    assert lookup.pending is False


@pytest.mark.asyncio
async def test_lookup_sorts_sentence_mode_parts_by_seq():
    voice = _Voice(
        lambda request: _deliveries(
            _delivery(seq=2, combined="asset-2", delivery_id="d-2"),
            _delivery(seq=0, combined="asset-0", delivery_id="d-0"),
            _delivery(seq=1, combined="asset-1", delivery_id="d-1"),
        )
    )
    async with voice.client() as client:
        lookup = await VoiceDeliveryClient(client, _settings()).lookup(
            run_id=RUN_ID, turn_ref=TURN_REF
        )

    assert lookup.parts == (
        VoicePart(seq=0, asset_id="asset-0"),
        VoicePart(seq=1, asset_id="asset-1"),
        VoicePart(seq=2, asset_id="asset-2"),
    )


def test_unconfigured_client_reports_not_configured():
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: _deliveries()))
    assert VoiceDeliveryClient(client, _settings(voice_service_url="")).configured is False
    assert (
        VoiceDeliveryClient(client, _settings(voice_service_token=" ")).configured is False
    )


@pytest.mark.asyncio
async def test_lookup_raises_on_transport_error():
    voice = _Voice(lambda request: httpx.ConnectError("boom", request=request))
    async with voice.client() as client:
        with pytest.raises(VoiceUnavailable):
            await VoiceDeliveryClient(client, _settings()).lookup(
                run_id=RUN_ID, turn_ref=TURN_REF
            )


@pytest.mark.asyncio
async def test_lookup_raises_on_timeout():
    async def handle(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(1)
        return _deliveries()

    # 시한은 진입점이 클라이언트를 만들 때 싣는다(ADR-0035 X3).
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), timeout=0.01
    ) as client:
        with pytest.raises(VoiceUnavailable):
            await VoiceDeliveryClient(client, _settings()).lookup(
                run_id=RUN_ID, turn_ref=TURN_REF
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [500, 501])
async def test_lookup_raises_on_server_error(status_code):
    voice = _Voice(lambda request: httpx.Response(status_code))
    async with voice.client() as client:
        with pytest.raises(VoiceUnavailable):
            await VoiceDeliveryClient(client, _settings()).lookup(
                run_id=RUN_ID, turn_ref=TURN_REF
            )


@pytest.mark.asyncio
async def test_read_asset_returns_bytes_and_requests_content_path():
    voice = _Voice(
        lambda request: httpx.Response(
            200, content=b"RIFFwave", headers={"Content-Type": "audio/wav"}
        )
    )
    async with voice.client() as client:
        content = await VoiceDeliveryClient(client, _settings()).read_asset(ASSET_A)

    assert content == b"RIFFwave"
    request = voice.calls[0]
    assert request.url.path == f"/api/v1/tts/assets/{ASSET_A}/content"
    assert request.headers["Authorization"] == "Bearer product-token"


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [404, 409])
async def test_read_asset_returns_none_for_missing_or_unstored(status_code):
    voice = _Voice(lambda request: httpx.Response(status_code))
    async with voice.client() as client:
        content = await VoiceDeliveryClient(client, _settings()).read_asset(ASSET_A)

    assert content is None


@pytest.mark.asyncio
async def test_read_asset_raises_on_server_error():
    voice = _Voice(lambda request: httpx.Response(500))
    async with voice.client() as client:
        with pytest.raises(VoiceUnavailable):
            await VoiceDeliveryClient(client, _settings()).read_asset(ASSET_A)


@pytest.mark.asyncio
async def test_read_asset_rejects_declared_length_over_limit():
    voice = _Voice(lambda request: httpx.Response(200, content=b"x" * 64))
    async with voice.client() as client:
        settings = _settings(voice_asset_max_bytes=16)
        with pytest.raises(VoiceUnavailable):
            await VoiceDeliveryClient(client, settings).read_asset(ASSET_A)


@pytest.mark.asyncio
async def test_read_asset_rejects_streamed_bytes_over_limit():
    async def chunks():
        for _ in range(8):
            yield b"x" * 8

    # Content-Length 없이 흘러 오는 응답도 누적 크기로 막는다.
    voice = _Voice(lambda request: httpx.Response(200, content=chunks()))
    async with voice.client() as client:
        settings = _settings(voice_asset_max_bytes=16)
        with pytest.raises(VoiceUnavailable):
            await VoiceDeliveryClient(client, settings).read_asset(ASSET_A)
