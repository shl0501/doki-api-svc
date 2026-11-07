import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services.character import chat_svc
from app.services.chat_stream.retrieval import reconcile_turns_detailed
from app.services.chat_stream import reconcile_schedule as schedule
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.types import GenerationExecutionMode
from tests.test_chat_stream_persistence import _seed_turn, maker as maker
from tests.chat_clients import make_chat


async def test_due_schedule_moves_missing_prefix_aside_and_retains_unfinished(
    maker, monkeypatch
):
    first_id, _ = await _seed_turn(maker, user_message="pending")
    async with maker() as db:
        first = await db.get(ChatStreamTurn, first_id)
        first.chat_svc_run_id = "run"
        first.reconcile_available_at = datetime.now(UTC) - timedelta(seconds=2)
        for index in range(32):
            db.add(
                ChatStreamTurn(
                    id=f"later-{index:02d}",
                    member_id=first.member_id,
                    character_id=first.character_id,
                    chatting_room_id=first.chatting_room_id,
                    client_message_id=f"later-{index:02d}",
                    user_message="pending",
                    chat_svc_run_id="run",
                    status="pending",
                    reconcile_available_at=datetime.now(UTC) - timedelta(seconds=1),
                )
            )
        await db.commit()
    calls = []

    async def missing(chat, member_id, run_id, client_id):
        calls.append(client_id)
        return 404, None

    monkeypatch.setattr(chat_svc, "generation_result", missing)
    first = await reconcile_turns_detailed(make_chat(), maker, run_id="run")
    second = await reconcile_turns_detailed(make_chat(), maker, run_id="run")
    third = await reconcile_turns_detailed(make_chat(), maker, run_id="run")
    assert first.checked == 32 and second.checked == 1
    assert len(calls) == len(set(calls)) == 33
    assert third.checked == 0 and third.unfinished and third.next_due is not None
    async with maker() as db:
        turns = list(await db.scalars(select(ChatStreamTurn)))
        assert all(t.status == "pending" and t.reconcile_miss_count == 1 for t in turns)


def ready(client_id, run_id="run", message="pending"):
    return 200, {
        "runId": run_id,
        "clientMessageId": client_id,
        "generationJobId": "job-1",
        "turnNo": 1,
        "attempt": 1,
        "executionMode": "inline",
        "status": "ready",
        "userMessage": message,
        "terminal": {
            "eventId": 2,
            "eventType": "output_ready",
            "occurredAt": "2026-09-04T09:30:00Z",
            "data": {"turnNo": 1, "segments": [{"segmentId": "s-1", "text": "reply"}]},
        },
    }


async def bind_run(maker):
    turn_id, room_id = await _seed_turn(maker, user_message="pending")
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.chat_svc_run_id = "run"
        await db.commit()
    return turn_id, room_id


async def test_lost_ready_beyond_missing_prefix_is_recovered(maker, monkeypatch):
    turn_id, room_id = await bind_run(maker)
    async with maker() as db:
        first = await db.get(ChatStreamTurn, turn_id)
        first.reconcile_available_at = datetime.now(UTC) - timedelta(seconds=2)
        for index in range(32):
            db.add(
                ChatStreamTurn(
                    id=f"later-{index:02d}",
                    member_id=first.member_id,
                    character_id=first.character_id,
                    chatting_room_id=room_id,
                    client_message_id=f"later-{index:02d}",
                    user_message="pending",
                    chat_svc_run_id="run",
                    status="pending",
                    reconcile_available_at=datetime.now(UTC) - timedelta(seconds=1),
                )
            )
        await db.commit()
    calls = []

    async def lookup(chat, mid, rid, client_id):
        calls.append(client_id)
        return ready(client_id) if client_id == "later-31" else (404, None)

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    assert (await reconcile_turns_detailed(make_chat(), maker, run_id="run")).checked == 32
    result = await reconcile_turns_detailed(make_chat(), maker, run_id="run")
    assert result.checked == 1 and result.unfinished
    async with maker() as db:
        assert (await db.get(ChatStreamTurn, "later-31")).status == "completed"
    assert len(calls) == 33


async def test_explicit_recovery_bypasses_delay_but_not_live_claim(maker, monkeypatch):
    turn_id, _ = await bind_run(maker)
    calls = []

    async def lookup(chat, mid, rid, client_id):
        calls.append(client_id)
        return (404, None) if len(calls) == 1 else ready(client_id)

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    await reconcile_turns_detailed(make_chat(), maker, turn_ids=[turn_id])
    assert (await reconcile_turns_detailed(make_chat(), maker, run_id="run")).checked == 0
    filters = schedule.conditions(turn_ids=[turn_id])
    claim = (await schedule.claim(maker, filters, targeted=True))[0]
    assert (await reconcile_turns_detailed(make_chat(), maker, turn_ids=[turn_id])).checked == 0
    await schedule.defer(maker, claim)
    result = await reconcile_turns_detailed(make_chat(), maker, turn_ids=[turn_id])
    assert result.checked == 1 and not result.unfinished and len(calls) == 2


async def test_late_missing_result_cannot_redefer_accepted_or_ready(maker, monkeypatch):
    turn_id, _ = await bind_run(maker)
    entered, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def lookup(chat, mid, rid, client_id):
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            await release.wait()
            return 404, None
        return ready(client_id)

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    old = asyncio.create_task(reconcile_turns_detailed(make_chat(), maker, turn_ids=[turn_id]))
    await entered.wait()
    async with maker() as db:
        await ChatStreamLedger.record_accepted(
            db,
            turn_id=turn_id,
            event_id=1,
            generation_job_id="job-1",
            attempt=1,
            execution_mode=GenerationExecutionMode.INLINE,
        )
        await db.commit()
    assert not (await reconcile_turns_detailed(make_chat(), maker, turn_ids=[turn_id])).unfinished
    release.set()
    assert not (await old).unfinished
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == "completed" and turn.reconcile_miss_count == 0
        assert turn.reconcile_claim_token is None


async def test_expired_claim_is_recovered_and_old_owner_is_fenced(maker):
    turn_id, _ = await bind_run(maker)
    filters = schedule.conditions(turn_ids=[turn_id])
    old = (await schedule.claim(maker, filters))[0]
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        turn.reconcile_lease_until = turn.reconcile_available_at = datetime.now(
            UTC
        ) - timedelta(seconds=1)
        await db.commit()
    current = (await schedule.claim(maker, filters))[0]
    assert current.reconcile_claim_token != old.reconcile_claim_token
    await schedule.defer(maker, old, missing=True)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.reconcile_claim_token == current.reconcile_claim_token
        assert turn.reconcile_miss_count == 0


async def test_closed_cleanup_does_not_trust_preclosure_cached_missing(
    maker, monkeypatch
):
    turn_id, _ = await bind_run(maker)

    async def lookup(chat, mid, rid, client_id):
        return ready(client_id)

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    result = await reconcile_turns_detailed(
        make_chat(),
        maker, run_id="run", confirmed_closed=True, cache={turn_id: (404, None)}
    )
    assert not result.unfinished
    async with maker() as db:
        assert (await db.get(ChatStreamTurn, turn_id)).status == "completed"


async def test_negative_backoff_caps_at_thirty_seconds_without_fabricating_failure(
    maker, monkeypatch
):
    turn_id, _ = await bind_run(maker)
    fixed = datetime(2030, 1, 1, tzinfo=UTC)

    async def clock(db, now=None):
        return fixed

    async def missing(*args):
        return 404, None

    monkeypatch.setattr(schedule.f, "database_now", clock)
    monkeypatch.setattr(chat_svc, "generation_result", missing)
    for delay in (1, 2, 4, 8, 16, 30, 30):
        result = await reconcile_turns_detailed(make_chat(), maker, turn_ids=[turn_id])
        assert result.unfinished and result.next_due == fixed + timedelta(seconds=delay)
    async with maker() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == "pending" and turn.failure_code is None
        assert turn.reconcile_miss_count == 6


async def test_existing_canonical_history_is_served_with_more_than_32_unfinished(
    maker, monkeypatch
):
    from app.models.chatting.chatting_history import ChattingHistory
    from app.services.conversation.service import list_messages

    first_id, room_id = await bind_run(maker)
    async with maker() as db:
        first = await db.get(ChatStreamTurn, first_id)
        member_id, character_id = first.member_id, first.character_id
        for index in range(32):
            db.add(
                ChatStreamTurn(
                    member_id=member_id,
                    character_id=character_id,
                    chatting_room_id=room_id,
                    client_message_id=f"other-{index}",
                    user_message="pending",
                    chat_svc_run_id="run",
                    status="pending",
                )
            )
        db.add(
            ChattingHistory(
                chatting_room_id=room_id,
                content="canonical history",
                sender_type="user",
                message_type="dialogue",
            )
        )
        await db.commit()

    async def missing(*args):
        return 404, None

    monkeypatch.setattr(chat_svc, "generation_result", missing)
    async with maker() as db:
        messages, _ = await list_messages(
            make_chat(),
            db, member_id=member_id, character_id=character_id
        )
        assert any(item.content == "canonical history" for item in messages)


async def test_expired_never_bound_rows_free_budget_and_cannot_late_bind(
    maker, monkeypatch
):
    from uuid import uuid4
    from app.config import get_settings
    from app.services.conversation import finalization as f
    from app.services.conversation.finalization_types import RunIdentity

    turn_id, room_id = await _seed_turn(maker, user_message="pending")
    monkeypatch.setattr(get_settings(), "chat_stream_max_unfinished_per_pair", 1)
    async with maker() as db:
        old = await db.get(ChatStreamTurn, turn_id)
        member_id, character_id = old.member_id, old.character_id
        old.created_at = datetime.now(UTC) - timedelta(minutes=10)
        await db.commit()
    async with maker() as db:
        replacement = await ChatStreamLedger.admit(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=room_id,
            client_message_id="after-crash",
            user_message="pending",
        )
        await db.commit()
        assert replacement.created and replacement.turn.id != turn_id
    async with maker() as db:
        with pytest.raises(LookupError):
            await f.bind_admitted_run(
                db,
                turn_id=turn_id,
                identity=RunIdentity(
                    "slow-response-run", member_id, character_id, uuid4()
                ),
            )
        assert await db.get(ChatStreamTurn, turn_id) is None
