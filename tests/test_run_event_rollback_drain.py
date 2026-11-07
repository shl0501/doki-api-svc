import asyncio
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import update

from app.config import get_settings
from app.models.chatting.chat_run_event_receipt import ChatRunEventReceipt as Receipt
from app.models.chatting.chat_run_control_projection import ChatRunControlProjection
from app.services.character.chat_svc_events import RunEventV1
from app.services.conversation import run_event_consumer as consumer
from app.services.conversation.run_event_application import apply_run_event
from tests.test_run_event_application import maker, seed_event
from tests.test_run_state_projection import state_event
from tests.chat_clients import make_chat


@pytest.mark.parametrize('enrolled', [False, True])
async def test_flag_off_still_discovers_unseen_state_after_every_receipt_acked(maker, monkeypatch, enrolled):
    base = None
    if enrolled:
        _, base = await seed_event(maker)
        async with maker() as db:
            await apply_run_event(db, RunEventV1.parse(base))
            await apply_run_event(db, state_event(base, version=2, used=1))
            await db.execute(update(Receipt).values(ack_pending=False, payload=None))
            await db.commit()
    settings = get_settings().model_copy(update={'chat_run_events_enabled': False})
    monkeypatch.setattr(consumer, 'get_settings', lambda: settings)
    async def receive(*args, **kwargs):
        async with maker() as db:
            await apply_run_event(db, state_event(base, version=3, status='ABANDONED', used=1))
            await db.commit()
        raise asyncio.CancelledError
    consume = AsyncMock(side_effect=receive)
    monkeypatch.setattr(consumer, 'consume_once', consume)
    monkeypatch.setattr(consumer.asyncio, 'sleep', AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await consumer.consume_events(make_chat(), maker, poll_seconds=.01)
    assert consume.await_count == int(enrolled)
    if enrolled:
        async with maker() as db:
            assert (await db.get(ChatRunControlProjection, base['runId'])).status == 'ABANDONED'
