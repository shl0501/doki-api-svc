from unittest.mock import AsyncMock
import pytest
from app.services.character import chat_svc_recovery as transport
from tests.test_run_event_application import signed
from tests.chat_clients import make_chat

REF = dict(ownerId='1', runId='run', jobId='job', attempt=1, clientMessageId='client', executionMode='worker')


@pytest.mark.asyncio
@pytest.mark.parametrize('corrupt', [None, 'reference', 'count', 'unknown'])
async def test_recovery_transport_validates_exact_ordered_envelope(monkeypatch, corrupt):
    chat = make_chat()
    item = dict(reference=REF, runEvent=None, errorCode=None)
    if corrupt == 'reference':
        item['reference'] = REF | {'ownerId': 'other'}
    if corrupt == 'unknown':
        item['unexpected'] = True
    request = AsyncMock(return_value={'results': [] if corrupt == 'count' else [item]})
    monkeypatch.setattr(transport, '_request', request)
    if corrupt:
        with pytest.raises(transport.RecoveryTransportError):
            await transport.recover_generations(chat, [REF])
    else:
        result = await transport.recover_generations(chat, [REF])
        assert result == [(None, None)]
    request.assert_awaited_once_with(chat, '/internal/generations:recover', {'references': [REF]}, max_bytes=384*1024)


@pytest.mark.asyncio
@pytest.mark.parametrize('refs', [[], [REF]*21, [REF, REF], [REF | {'attempt': True}], [REF | {'executionMode': 'unknown'}]])
async def test_invalid_recovery_request_does_no_io(monkeypatch, refs):
    request = AsyncMock()
    monkeypatch.setattr(transport, '_request', request)
    with pytest.raises(ValueError):
        await transport.recover_generations(make_chat(), refs)
    request.assert_not_awaited()


@pytest.mark.asyncio
async def test_compatibility_generation_point_stops_at_bounded_body(monkeypatch):
    import httpx
    from app.services.character import chat_svc
    from tests.test_chat_svc import _injected
    class Body(httpx.AsyncByteStream):
        def __init__(self):
            self.read = 0
            self.closed = False
        async def __aiter__(self):
            for _ in range(70):
                self.read += 1
                yield b'x' * 16_384
        async def aclose(self):
            self.closed = True
    body = Body()
    client, rest = _injected(lambda request: httpx.Response(200, stream=body))
    chat = rest
    try:
        assert await chat_svc.generation_result(chat, 1, 'run', 'client') == (None, None)
        assert body.closed and body.read <= 65
    finally:
        await client.aclose()
