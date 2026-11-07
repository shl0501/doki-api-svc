import pytest

from app.services.character import chat_svc_events as transport
from tests.chat_clients import make_chat


def references(count=2):
    return [dict(eventId=f'state:{index}', claimToken=f'token-{index}',
                 schemaVersion=1, digest='a' * 64) for index in range(count)]


@pytest.mark.parametrize('acknowledged', [[], ['state:1'], ['state:1', 'state:0']])
async def test_batch_ack_accepts_only_explicit_proof(monkeypatch, acknowledged):
    assert callable(getattr(transport, 'ack_events', None))
    requests = []

    async def request(chat, path, body):
        requests.append((path, body))
        return {'acknowledged': acknowledged}

    monkeypatch.setattr(transport, '_request', request)
    assert await transport.ack_events(make_chat(), references()) == tuple(acknowledged)
    assert requests == [('/internal/run-events:ackBatch', {'acks': references()})]


@pytest.mark.parametrize('body', [None, [], {}, {'acknowledged': True},
    {'acknowledged': ['state:0', 'state:0']}, {'acknowledged': ['unknown']},
    {'acknowledged': [1]}, {'acknowledged': [{}]},
    {'acknowledged': [], 'extra': True}])
async def test_batch_ack_rejects_malformed_or_unrelated_proof(monkeypatch, body):
    assert callable(getattr(transport, 'ack_events', None))

    async def request(chat, path, request_body):
        return body

    monkeypatch.setattr(transport, '_request', request)
    with pytest.raises(transport.RunEventTransportError):
        await transport.ack_events(make_chat(), references())


async def test_batch_ack_enforces_existing_bound_and_unique_references(monkeypatch):
    assert callable(getattr(transport, 'ack_events', None))
    requests = []

    async def request(chat, path, body):
        requests.append(body)
        return {'acknowledged': []}

    monkeypatch.setattr(transport, '_request', request)
    assert await transport.ack_events(make_chat(), []) == ()
    with pytest.raises(ValueError):
        await transport.ack_events(make_chat(), references(21))
    with pytest.raises(ValueError):
        await transport.ack_events(make_chat(), [references()[0], references()[0]])
    assert requests == []
    assert await transport.ack_events(make_chat(), references(20)) == ()
    assert requests == [{'acks': references(20)}]
