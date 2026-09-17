"""A durable reference ceiling rejects new work without consuming its identity."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.api.routes import conversation_stream
from app.config import Settings, get_settings
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chat_run_finalization import ChatRunFinalization
from app.models.chatting.chatting_history import ChattingHistory
from app.services.chat_stream.capacity import StreamCapacity
from app.services.chat_stream.upstream import ChatSvcUpstream
from app.services.conversation.finalization_types import StoredSettlement
from tests.test_conversation_stream_api import (
    _request,
    _missing_generation,
    _seed_member_and_character,
    _stream_app,
    maker,  # noqa: F401 -- shared SQLite fixture
)


@pytest.mark.parametrize("limit", [0, -1])
def test_unfinished_reference_limit_must_be_positive(limit):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, chat_stream_max_unfinished_per_pair=limit)


@pytest.mark.parametrize("operation", ["messages", "opening"])
@pytest.mark.parametrize("existing", ["new", "failed", "pending"])
async def test_reference_cap_preserves_existing_work_and_releases_stream_slot(
    monkeypatch,
    maker,  # noqa: F811 -- imported pytest fixture
    operation,
    existing,
):
    monkeypatch.setattr(conversation_stream.chat_svc, "generation_result", _missing_generation)
    await _seed_member_and_character(maker)
    monkeypatch.setenv("CHAT_STREAM_MAX_UNFINISHED_PER_PAIR", "1")
    get_settings.cache_clear()

    async def ensure_run(*_args):
        return "run-1"

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run", ensure_run)
    monkeypatch.setattr(
        conversation_stream.chat_svc, "ensure_run_for_stream", ensure_run
    )
    requests = []

    async def handle(request):
        requests.append(request)
        return httpx.Response(
            429,
            headers={"Retry-After": "1"},
            json={
                "detail": {
                    "error": {
                        "code": "GENERATION_CAPACITY_EXCEEDED",
                        "retryable": True,
                        "message": "busy",
                    }
                }
            },
        )

    capacity = StreamCapacity(limit=1)
    client_id = (
        "candidate"
        if operation == "messages"
        else conversation_stream._opening_client_message_id("run-1")
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        upstream = ChatSvcUpstream(
            http, Settings(_env_file=None, chat_svc_base_url="http://chat-svc.test")
        )
        app, _ = _stream_app(
            monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
        )
        try:
            context = await conversation_stream._resolve_context(
                member_id=42, character_ref="luna"
            )
            async with maker() as db:
                identity = await conversation_stream.chat_svc.resolve_run_identity(
                    42, context.character_id, "run-1"
                )
                await conversation_stream.finalization.register_run(
                    db, identity=identity
                )
                if existing != "pending":
                    db.add(
                        ChatStreamTurn(
                            id="occupying-turn",
                            member_id=42,
                            character_id=context.character_id,
                            chatting_room_id=context.chatting_room_id,
                            client_message_id="occupied",
                            user_message="already submitted",
                            chat_svc_run_id="run-1",
                            status="streaming",
                            generation_job_id="occupied-job",
                            generation_attempt=1,
                            execution_mode="inline",
                            last_event_id=1,
                        )
                    )
                if existing != "new":
                    failed = existing == "failed"
                    db.add(
                        ChatStreamTurn(
                            id="candidate-turn",
                            member_id=42,
                            character_id=context.character_id,
                            chatting_room_id=context.chatting_room_id,
                            client_message_id=client_id,
                            user_message="hello" if operation == "messages" else "",
                            operation_kind="message"
                            if operation == "messages"
                            else "opening",
                            chat_svc_run_id="run-1",
                            status=existing,
                            generation_job_id="prior-job" if failed else None,
                            generation_attempt=1 if failed else 0,
                            execution_mode="inline" if failed else None,
                            last_event_id=2 if failed else 0,
                            terminal_event_id=2 if failed else None,
                            failure_code="TEMPORARY" if failed else None,
                            failure_retryable=True if failed else None,
                        )
                    )
                await db.commit()

            response = await _request(
                app,
                "POST",
                f"/api/v1/conversations/luna/{operation}:stream",
                json={"message": "hello", "client_message_id": client_id}
                if operation == "messages"
                else {},
            )
            assert capacity.active == 0
            if existing == "pending":
                assert response.status_code == 429
                assert response.json() == {
                    "detail": {
                        "code": "GENERATION_CAPACITY_EXCEEDED",
                        "retryable": True,
                    }
                }
                assert response.headers["x-chat-turn-id"] == "candidate-turn"
                assert len(requests) == 1
                assert json.loads(requests[0].content)["clientMessageId"] == client_id
            else:
                assert response.status_code == 503
                assert response.json() == {
                    "detail": {
                        "code": "CHAT_STREAM_CAPACITY_EXCEEDED",
                        "retryable": True,
                    }
                }
                assert "x-chat-turn-id" not in response.headers
                assert not requests
            assert response.headers["retry-after"] == "1"
            async with maker() as db:
                rows = list(await db.scalars(select(ChatStreamTurn)))
                assert len(rows) == (2 if existing == "failed" else 1)
                assert list(await db.scalars(select(ChattingHistory))) == []
                if existing != "new":
                    row = await db.get(ChatStreamTurn, "candidate-turn")
                    assert row.status == existing
                    if existing == "failed":
                        assert (
                            row.generation_job_id,
                            row.generation_attempt,
                            row.terminal_event_id,
                            row.failure_code,
                            row.failure_retryable,
                        ) == ("prior-job", 1, 2, "TEMPORARY", True)
        finally:
            get_settings.cache_clear()


@pytest.mark.parametrize("operation", ["messages", "opening"])
async def test_closed_unbound_receipt_is_not_reclaimed_or_dispatched(
    monkeypatch,
    maker,  # noqa: F811 -- imported pytest fixture
    operation,
):
    await _seed_member_and_character(maker)
    requests = []

    async def ensure(*args):
        return "run-1"

    async def remote(request):
        requests.append(request)
        return httpx.Response(500)

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run", ensure)
    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure)
    async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
        upstream = ChatSvcUpstream(
            client, Settings(_env_file=None, chat_svc_base_url="http://chat-svc.test")
        )
        capacity = StreamCapacity(limit=1)
        app, _ = _stream_app(
            monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
        )
        try:
            context = await conversation_stream._resolve_context(
                member_id=42, character_ref="luna"
            )
            client_id = (
                "expired"
                if operation == "messages"
                else conversation_stream._opening_client_message_id("run-1")
            )
            async with maker() as db:
                db.add(
                    ChatStreamTurn(
                        id="closed-unbound",
                        member_id=42,
                        character_id=context.character_id,
                        chatting_room_id=context.chatting_room_id,
                        client_message_id=client_id,
                        user_message="hello" if operation == "messages" else "",
                        operation_kind="message"
                        if operation == "messages"
                        else "opening",
                        status="failed",
                        failure_code="CALL_CLOSED_BEFORE_BIND",
                        failure_retryable=False,
                        created_at=datetime.now(UTC) - timedelta(minutes=5),
                        updated_at=datetime.now(UTC) - timedelta(minutes=5),
                    )
                )
                await db.commit()
            response = await _request(
                app,
                "POST",
                f"/api/v1/conversations/luna/{operation}:stream",
                json={"message": "hello", "client_message_id": client_id}
                if operation == "messages"
                else {},
            )
            assert response.status_code == 409
            assert response.json() == {
                "detail": {"code": "CALL_FINALIZATION_IN_PROGRESS"}
            }
            assert not requests and capacity.active == 0
            async with maker() as db:
                rows = list(await db.scalars(select(ChatStreamTurn)))
                assert len(rows) == 1
                assert (
                    rows[0].id,
                    rows[0].status,
                    rows[0].chat_svc_run_id,
                    rows[0].generation_job_id,
                ) == ("closed-unbound", "failed", None, None)
        finally:
            get_settings.cache_clear()


async def test_rejected_historical_pending_reference_requeues_closed_cleanup(
    monkeypatch,
    maker,  # noqa: F811 -- imported pytest fixture
):
    await _seed_member_and_character(maker)
    requests = []

    async def remote(request):
        requests.append(request)
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
        upstream = ChatSvcUpstream(
            client, Settings(_env_file=None, chat_svc_base_url="http://chat-svc.test")
        )
        capacity = StreamCapacity(limit=1)
        app, _ = _stream_app(
            monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
        )
        try:
            context = await conversation_stream._resolve_context(
                member_id=42, character_ref="luna"
            )
            async with maker() as db:
                identity = await conversation_stream.chat_svc.resolve_run_identity(
                    42, context.character_id, "run-1"
                )
                await conversation_stream.finalization.register_run(
                    db, identity=identity
                )
                run = await db.get(ChatRunFinalization, "run-1")
                cached = StoredSettlement(
                    run_id="run-1",
                    stage_uid=identity.stage_uid,
                    passed=True,
                    affinity_score=None,
                    affinity_target=None,
                    reason_codes=(),
                    final_dialogue=None,
                    applied_stage=1,
                ).to_json()
                completed = datetime(2026, 9, 1, tzinfo=UTC)
                run.state, run.settlement, run.completed_at = (
                    "succeeded",
                    cached,
                    completed,
                )
                db.add(
                    ChatStreamTurn(
                        id="historical-pending",
                        member_id=42,
                        character_id=context.character_id,
                        chatting_room_id=context.chatting_room_id,
                        client_message_id="historical",
                        user_message="hello",
                        chat_svc_run_id="run-1",
                        status="pending",
                    )
                )
                await db.commit()
            response = await _request(
                app,
                "POST",
                "/api/v1/conversations/luna/messages:stream",
                json={"message": "hello", "client_message_id": "historical"},
            )
            assert response.status_code == 409 and not requests and capacity.active == 0
            async with maker() as db:
                run = await db.get(ChatRunFinalization, "run-1")
                assert run.state == "pending" and run.force_finalize
                assert run.settlement == cached
                assert run.completed_at.replace(tzinfo=UTC) == completed
                assert (
                    await db.get(ChatStreamTurn, "historical-pending")
                ).status == "pending"
        finally:
            get_settings.cache_clear()


@pytest.mark.parametrize("pause_at", ["ensure", "identity"])
async def test_late_prebind_owner_returns_conflict_after_reference_cleanup(
    monkeypatch,
    maker,  # noqa: F811 -- imported pytest fixture
    pause_at,
):
    await _seed_member_and_character(maker)
    entered, release = asyncio.Event(), asyncio.Event()
    requests = []

    async def ensure(*args):
        if pause_at == "ensure":
            entered.set()
            await release.wait()
        return "run-1"

    original_identity = conversation_stream.chat_svc.resolve_run_identity

    async def identity(*args):
        if pause_at == "identity":
            entered.set()
            await release.wait()
        return await original_identity(*args)

    async def remote(request):
        requests.append(request)
        return httpx.Response(500)

    monkeypatch.setattr(conversation_stream.chat_svc, "ensure_run_for_stream", ensure)
    monkeypatch.setattr(conversation_stream.chat_svc, "resolve_run_identity", identity)
    async with httpx.AsyncClient(transport=httpx.MockTransport(remote)) as client:
        upstream = ChatSvcUpstream(
            client, Settings(_env_file=None, chat_svc_base_url="http://chat-svc.test")
        )
        capacity = StreamCapacity(limit=1)
        app, _ = _stream_app(
            monkeypatch, upstream=upstream, capacity=capacity, session_factory=maker
        )
        task = asyncio.create_task(
            _request(
                app,
                "POST",
                "/api/v1/conversations/luna/messages:stream",
                json={"message": "hello", "client_message_id": "old-owner"},
            )
        )
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
            async with maker() as db:
                turn = await db.scalar(select(ChatStreamTurn))
                assert await conversation_stream.ChatStreamLedger.delete_unbound(
                    db, turn_id=turn.id
                )
                await db.commit()
            release.set()
            response = await asyncio.wait_for(task, timeout=2)
            assert response.status_code == 409
            assert (
                response.json()["detail"]["code"] == "CHAT_STREAM_ADMISSION_IN_PROGRESS"
            )
            assert response.headers["retry-after"] == "1"
            assert not requests and capacity.active == 0
        finally:
            release.set()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            get_settings.cache_clear()
