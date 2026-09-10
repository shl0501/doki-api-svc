"""Actual relay acceptance wakes durable recovery without synthesizing history."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
from sqlalchemy import select

from app.api.routes import conversation_stream
from app.models.chatting.chat_run_finalization import ChatRunFinalization
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.upstream import ManagedUpstream
from tests.test_conversation_stream_api import (
    BytesStream,
    _accepted,
    _output_ready,
    _request,
    _seed_member_and_character,
    _stream_app,
    maker,  # noqa: F401 -- shared pytest fixture
)


async def setup(monkeypatch, factory):
    await _seed_member_and_character(factory)

    async def ensure(*args):
        return "run-1"

    async def unavailable(*args):
        return None, None

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure)
    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", unavailable)


class Upstream:
    def __init__(self, stream_type):
        self.stream_type = stream_type
        self.streams = []

    async def open_message(self, **kwargs):
        stream = self.stream_type([_accepted(), _output_ready()])
        self.streams.append(stream)
        return ManagedUpstream(
            httpx.Response(
                200, stream=stream, headers={"Content-Type": "text/event-stream"}
            )
        )


async def test_real_relay_records_acceptance_before_consuming_later_frames(
    monkeypatch,
    maker,  # noqa: F811 -- imported pytest fixture
):
    await setup(monkeypatch, maker)
    observed = []

    class InspectAfterAccepted(BytesStream):
        async def __aiter__(self):
            yield self.chunks[0]
            async with maker() as db:
                turn = await db.scalar(select(ChatStreamTurn))
                run = await db.get(ChatRunFinalization, "run-1")
                observed.append(
                    (
                        turn.status,
                        turn.generation_job_id,
                        turn.generation_attempt,
                        turn.execution_mode,
                        run.requested_turn_no,
                    )
                )
                assert list(await db.scalars(select(ChattingHistory))) == []
            yield self.chunks[1]

    upstream = Upstream(InspectAfterAccepted)
    capacity = StreamCapacity(limit=1)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        response = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "live"},
        )
        assert response.status_code == 200
        # The source is unavailable: acceptance remains durable, terminal is withheld.
        assert b"event: output_ready" not in response.content
        assert observed == [("streaming", "job-1", 1, "inline", 1)]
        assert capacity.active == 0
    finally:
        settings.cache_clear()


async def test_lost_response_retains_acceptance_and_unknown_source_preserves_claim(
    monkeypatch,
    maker,  # noqa: F811 -- imported pytest fixture
):
    await setup(monkeypatch, maker)
    after_accepted = asyncio.Event()

    class Hang(BytesStream):
        async def __aiter__(self):
            yield self.chunks[0]
            after_accepted.set()
            await asyncio.Event().wait()

    upstream = Upstream(Hang)
    capacity = StreamCapacity(limit=1)
    app, settings = _stream_app(
        monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
    )
    try:
        task = asyncio.create_task(
            _request(
                app,
                "POST",
                "/api/v1/conversations/luna/messages:stream",
                json={"message": "hello", "client_message_id": "live"},
            )
        )
        try:
            await asyncio.wait_for(after_accepted.wait(), timeout=2)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        assert capacity.active == 0 and upstream.streams[0].closed
        token = uuid4()
        async with maker() as db:
            turn = await db.scalar(select(ChatStreamTurn))
            assert (turn.status, turn.generation_job_id, turn.generation_attempt) == (
                "streaming",
                "job-1",
                1,
            )
            turn.reconcile_claim_token = token
            turn.reconcile_available_at = turn.reconcile_lease_until = datetime.now(
                UTC
            ) + timedelta(seconds=30)
            run = await db.get(ChatRunFinalization, "run-1")
            version = run.request_version
            await db.commit()
        upstream.stream_type = BytesStream
        replay = await _request(
            app,
            "POST",
            "/api/v1/conversations/luna/messages:stream",
            json={"message": "hello", "client_message_id": "live"},
        )
        assert replay.status_code == 503
        assert replay.json()["detail"]["code"] == "CHAT_STREAM_UNAVAILABLE"
        assert len(upstream.streams) == 1
        async with maker() as db:
            turn = await db.scalar(select(ChatStreamTurn))
            assert turn.reconcile_claim_token == token
            assert (
                await db.get(ChatRunFinalization, "run-1")
            ).request_version == version
            assert list(await db.scalars(select(ChattingHistory))) == []
        assert capacity.active == 0
    finally:
        settings.cache_clear()
