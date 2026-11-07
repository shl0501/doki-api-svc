from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from types import SimpleNamespace

import httpx
import pytest
from app.errors import DomainError
from sqlalchemy import BigInteger, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.ext.compiler import compiles

import app.models  # noqa: F401
from app.config import Settings
from app.db.base import Base
from app.models.character.character import Character
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.models.chatting.chatting_history import ChattingHistory
from app.models.chatting.chatting_room import ChattingRoom
from app.models.member.member import Member
from app.models.member.member_character import MemberCharacter
from app.services.character import chat_svc
from app.services.character.chat_svc_batch import (
    CanonicalGenerationResult,
    ChatSvcBatchInvalid,
    ChatSvcBatchTooLarge,
    GenerationReference,
    decode_batch_response,
)
from app.services.character.chat_svc_http import ChatSvcRest
from app.services.chat_stream.ledger import user_message_fingerprint
from app.services.chat_stream.retrieval import hydrate_history_page
from app.services.chat_stream import retrieval
from app.services.conversation import service as conversation_service
from app.services.common.capacity import CapacityBudgets, install_budgets
from tests.chat_clients import make_chat


@compiles(BigInteger, "sqlite")
def _sqlite_bigint(type_, compiler, **kw):  # noqa: ARG001
    return "INTEGER"


@pytest.fixture
async def maker():
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    yield factory
    await engine.dispose()


def _body(reference, index: int) -> dict:
    return {
        "runId": reference.run_id,
        "clientMessageId": reference.client_message_id,
        "generationJobId": reference.generation_job_id,
        "turnNo": index + 1,
        "attempt": reference.attempt,
        "executionMode": reference.execution_mode.value,
        "status": "ready",
        "userMessage": f"user-{index}",
        "terminal": {
            "eventId": reference.terminal_event_id,
            "eventType": "output_ready",
            "occurredAt": "2026-09-09T00:00:00Z",
            "data": {
                "turnNo": index + 1,
                "segments": [{"segmentId": f"segment-{index}", "text": f"reply-{index}"}],
            },
        },
    }


async def _seed_page(maker, *, turn_count: int = 99) -> list[ChattingHistory]:
    async with maker() as db:
        member = Member(id=1, nickname="owner")
        character = Character(id=1, name="character", handle="character")
        pair = MemberCharacter(id=1, member=member, character=character)
        room = ChattingRoom(
            id=1,
            member=member,
            character=character,
            member_character=pair,
        )
        db.add(room)
        await db.flush()
        for index in range(turn_count):
            text = f"user-{index}"
            turn = ChatStreamTurn(
                id=f"turn-{index}",
                member_id=1,
                character_id=1,
                chatting_room_id=1,
                client_message_id=f"client-{index}",
                user_message="",
                user_message_fingerprint=user_message_fingerprint(text),
                chat_svc_run_id=f"run-{index}",
                generation_job_id=f"job-{index}",
                generation_attempt=1,
                execution_mode="inline",
                status="completed",
                terminal_event_id=index + 1,
                last_event_id=index + 1,
            )
            db.add(turn)
            if index == 0:
                db.add(
                    ChattingHistory(
                        chatting_room_id=1,
                        chat_stream_turn_id=turn.id,
                        chat_segment_index=-1,
                        sender_type="user",
                        message_type="text",
                    )
                )
            db.add(
                ChattingHistory(
                    chatting_room_id=1,
                    chat_stream_turn_id=turn.id,
                    chat_segment_index=0,
                    sender_type="character",
                    message_type="text",
                )
            )
        await db.commit()
    async with maker() as db:
        return list(await db.scalars(select(ChattingHistory).order_by(ChattingHistory.id)))


async def test_page_hydration_deduplicates_refs_and_reads_five_sequential_chunks(
    maker, monkeypatch
):
    """Returning to point reads, parallel chunks, or duplicate refs breaks this."""
    rows = await _seed_page(maker)
    calls: list[tuple] = []
    active = 0

    async def batch(chat, references, *, member_id, timeout):
        nonlocal active
        assert member_id == 1
        assert 0 < timeout <= 3.0
        assert active == 0
        active += 1
        calls.append(references)
        try:
            return tuple(
                CanonicalGenerationResult(reference, _body(reference, int(reference.run_id[4:])))
                for reference in references
            )
        finally:
            active -= 1

    async def point(*args, **kwargs):  # noqa: ARG001
        raise AssertionError("batch-enabled page hydration used a point GET")

    monkeypatch.setattr(chat_svc, "batch_generation_results", batch)
    monkeypatch.setattr(chat_svc, "generation_result", point)

    hydrated = await hydrate_history_page(make_chat(), maker, rows, member_id=1)

    assert [len(chunk) for chunk in calls] == [20, 20, 20, 20, 19]
    assert len({reference for chunk in calls for reference in chunk}) == 99
    assert [row.content for row in hydrated[:3]] == ["user-0", "reply-0", "reply-1"]
    assert hydrated[-1].content == "reply-98"


async def test_list_messages_uses_batch_only_when_rollout_flag_is_enabled(
    maker, monkeypatch
):
    """The rollout boundary is list_messages; previews and reconciliation remain point reads."""
    await _seed_page(maker, turn_count=2)
    calls = 0

    async def no_reconciliation(*args, **kwargs):  # noqa: ARG001
        return True

    async def batch(chat, references, **kwargs):  # noqa: ARG001
        nonlocal calls
        calls += 1
        return tuple(
            CanonicalGenerationResult(reference, _body(reference, int(reference.run_id[4:])))
            for reference in references
        )

    async def point(*args, **kwargs):  # noqa: ARG001
        raise AssertionError("enabled list_messages fell back to point reads")

    monkeypatch.setattr(conversation_service, "reconcile_turns", no_reconciliation)
    monkeypatch.setattr(
        conversation_service,
        "get_settings",
        lambda: SimpleNamespace(chat_history_batch_enabled=True, chat_event_driven_recovery_enabled=False),
    )
    monkeypatch.setattr(chat_svc, "batch_generation_results", batch)
    monkeypatch.setattr(chat_svc, "generation_result", point)

    async with maker() as db:
        messages, cursor = await conversation_service.list_messages(
            make_chat(),
            db, member_id=1, character_id=1, limit=100
        )

    assert cursor is None
    assert calls == 1
    assert [message.content for message in messages] == [
        "user-0",
        "reply-0",
        "reply-1",
    ]


def test_history_batch_rollout_defaults_off():
    assert Settings(_env_file=None).chat_history_batch_enabled is False


def test_batch_decoder_rejects_noncanonical_integer_and_terminal_shape():
    from app.services.chat_stream.types import GenerationExecutionMode

    with pytest.raises(ValueError):
        GenerationReference(
            "run", "client", "job", "1", 1, GenerationExecutionMode.INLINE
        )
    reference = GenerationReference(
        "run", "client", "job", 1, 1, GenerationExecutionMode.INLINE
    )
    body = _body(reference, 0)
    body["terminal"]["unexpected"] = True
    payload = httpx.Response(200, json={"results": [body]}).content
    with pytest.raises(ChatSvcBatchInvalid):
        decode_batch_response(payload, (reference,))


async def test_page_hydration_rejects_reordered_exact_results_without_point_fallback(
    maker, monkeypatch
):
    """Accepting response order independent of request can cross-wire dialogue."""
    rows = await _seed_page(maker, turn_count=2)

    async def reordered(chat, references, **kwargs):  # noqa: ARG001
        return tuple(
            CanonicalGenerationResult(reference, _body(reference, int(reference.run_id[4:])))
            for reference in reversed(references)
        )

    async def point(*args, **kwargs):  # noqa: ARG001
        raise AssertionError("strict batch failure must not fall back")

    monkeypatch.setattr(chat_svc, "batch_generation_results", reordered)
    monkeypatch.setattr(chat_svc, "generation_result", point)

    with pytest.raises(Exception) as exc_info:
        await hydrate_history_page(make_chat(), maker, rows, member_id=1)
    assert getattr(exc_info.value, "status_code", None) == 503


async def test_cancelled_page_hydration_records_separate_bounded_metric(
    maker, monkeypatch
):
    """Cancellation must finish the hydration observation without starting later chunks."""
    rows = await _seed_page(maker, turn_count=21)
    entered = asyncio.Event()

    async def blocked(chat, references, **kwargs):  # noqa: ARG001
        entered.set()
        await asyncio.Event().wait()

    retrieval.history_read_events.clear()
    monkeypatch.setattr(chat_svc, "batch_generation_results", blocked)
    task = asyncio.create_task(hydrate_history_page(make_chat(), maker, rows, member_id=1))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    event = retrieval.history_read_events[-1]
    assert event.operation == "hydration"
    assert event.requests == 1
    assert event.outcome == "cancelled"
    assert event.reason == "history_hydration_cancelled"


class _Chunks(httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes]):
        self.chunks = chunks

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self.chunks:
            yield chunk


async def test_batch_transport_stops_at_decoded_one_mib_and_releases_history_budget():
    """Reading or parsing an oversized body can retain unbounded upstream bytes."""
    chunks_read = 0

    class CountingChunks(_Chunks):
        async def __aiter__(self):
            nonlocal chunks_read
            async for chunk in super().__aiter__():
                chunks_read += 1
                yield chunk

    async def handler(request):
        return httpx.Response(
            200,
            headers={"Content-Encoding": "identity"},
            stream=CountingChunks([b"x" * (512 * 1024), b"y" * (512 * 1024 + 1), b"z"]),
        )

    budgets = CapacityBudgets(short=1, history=1, finalization=1, max_waiters=1, wait_seconds=1)
    install_budgets(budgets)
    settings = Settings(_env_file=None, chat_svc_base_url="https://chat.test")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rest = ChatSvcRest(client, settings)
        from app.services.character.chat_svc_batch import GenerationReference
        from app.services.chat_stream.types import GenerationExecutionMode

        reference = GenerationReference(
            "run", "client", "job", 1, 1, GenerationExecutionMode.INLINE
        )
        with pytest.raises(ChatSvcBatchTooLarge):
            await rest.batch_generation_results((reference,), member_id=1, timeout=1)

    assert chunks_read == 2
    assert budgets.lanes["history"].active == 0
    assert budgets.lanes["history"].waiting == 0
    install_budgets(None)


async def test_batch_transport_rejects_wrong_identity_and_releases_budget():
    """A 200 response with a different terminal identity is not canonical data."""
    from app.services.character.chat_svc_batch import GenerationReference
    from app.services.chat_stream.types import GenerationExecutionMode

    reference = GenerationReference(
        "run", "client", "job", 1, 1, GenerationExecutionMode.INLINE
    )
    wrong = _body(reference, 0)
    wrong["terminal"]["eventId"] = 2

    async def handler(request):
        return httpx.Response(200, json={"results": [wrong]})

    budgets = CapacityBudgets(short=1, history=1, finalization=1, max_waiters=1, wait_seconds=1)
    install_budgets(budgets)
    settings = Settings(_env_file=None, chat_svc_base_url="https://chat.test")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rest = ChatSvcRest(client, settings)
        with pytest.raises(ChatSvcBatchInvalid):
            await rest.batch_generation_results((reference,), member_id=1, timeout=1)
    assert budgets.lanes["history"].active == 0
    install_budgets(None)


async def test_batch_transport_rejects_one_oversized_result_item():
    from app.services.character.chat_svc_batch import GenerationReference
    from app.services.chat_stream.types import GenerationExecutionMode

    reference = GenerationReference(
        "run", "client", "job", 1, 1, GenerationExecutionMode.INLINE
    )
    oversized = _body(reference, 0)
    oversized["terminal"]["data"]["segments"][0]["text"] = "x" * (49 * 1024)

    async def handler(request):
        return httpx.Response(200, json={"results": [oversized]})

    budgets = CapacityBudgets(short=1, history=1, finalization=1, max_waiters=1, wait_seconds=1)
    install_budgets(budgets)
    settings = Settings(_env_file=None, chat_svc_base_url="https://chat.test")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rest = ChatSvcRest(client, settings)
        with pytest.raises(ChatSvcBatchTooLarge):
            await rest.batch_generation_results((reference,), member_id=1, timeout=1)
    install_budgets(None)

@pytest.mark.parametrize('committed_marker', [None, 1])
async def test_failed_committed_history_requires_durable_marker(maker, monkeypatch, committed_marker):
    import json
    rows = await _seed_page(maker, turn_count=1)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, 'turn-0')
        turn.status = 'failed'
        turn.failure_code = 'POST_COMMIT_FAILURE'
        turn.failure_retryable = True
        turn.committed_turn_no = committed_marker
        await db.commit()
    async def batch(chat, references, **kwargs):
        body = _body(references[0], 0)
        body['status'] = 'failed'
        body['terminal']['eventType'] = 'failed'
        body['terminal']['data'].update(committedTurnNo=1, errorCode='POST_COMMIT_FAILURE', retryable=True)
        return decode_batch_response(json.dumps({'results': [body]}).encode(), references)
    monkeypatch.setattr(chat_svc, 'batch_generation_results', batch)
    if committed_marker is None:
        with pytest.raises(DomainError):
            await hydrate_history_page(make_chat(), maker, rows, member_id=1)
    else:
        result = await hydrate_history_page(make_chat(), maker, rows, member_id=1)
        assert [item.content for item in result] == ['user-0', 'reply-0']
