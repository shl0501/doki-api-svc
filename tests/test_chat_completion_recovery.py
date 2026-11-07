"""Automatic finalization survives losing the generation SSE response."""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.models import ChattingRoom
from app.models.chatting.chat_run_finalization import ChatRunFinalization
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.conversation import finalization_worker as worker
from tests.services.test_call_finalization import NOW, seed
from tests.chat_clients import make_chat

pytestmark = pytest.mark.asyncio


async def test_binding_records_completion_check_before_remote_generation(db_session_factory):
    async with db_session_factory() as db:
        f, identity, _ = await seed(db)
        room = await db.scalar(select(ChattingRoom))
        admitted = await ChatStreamLedger.admit(
            db,
            member_id=identity.member_id,
            character_id=identity.character_id,
            chatting_room_id=room.id,
            client_message_id="lost-sse",
            user_message="hello",
        )
        await f.bind_admitted_run(db, turn_id=admitted.turn.id, identity=identity)
        await db.commit()

    # A fresh process/session can find the work before an accepted SSE is read.
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.state == "pending"
        assert row.request_version == 1
        assert not row.force_finalize


async def test_automatic_check_waits_for_source_completion(db_session_factory, monkeypatch, caplog):
    async with db_session_factory() as db:
        f, identity, _ = await seed(db)
        await f.request_run(db, run_id=identity.run_id, turn_no=10)
        claim = await f.claim_due(db, now=NOW + timedelta(seconds=1), lease_seconds=90)
        await db.commit()

    from app.services.chat_stream.reconcile_schedule import SweepResult

    async def unfinished(chat, _factory, _claim):
        return SweepResult(True, NOW + timedelta(seconds=5))

    async def active_run(*_args):
        # The authoritative snapshot must be read even with missing references,
        # so exhaustion/closure cannot remain hidden behind a rejected prefix.
        return {"chapter": {"status": "ACTIVE", "turnLimit": 10}, "turn": {"remaining": 1}}

    monkeypatch.setattr(worker, "_completed_turns_available", unfinished, raising=False)
    monkeypatch.setattr(worker, "_read_run", active_run)
    monkeypatch.setattr(worker, "now", lambda: NOW + timedelta(seconds=2))
    with caplog.at_level("INFO"):
        assert await worker.process_claim(make_chat(), db_session_factory, claim) == "deferred"
    assert any("outcome=deferred" in record.message and "finalization.attempt " in record.message for record in caplog.records)
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.state == "pending"
        assert row.last_error_code == "GENERATION_PENDING"
        assert row.available_at.replace(tzinfo=NOW.tzinfo) == NOW + timedelta(seconds=5)


async def test_lost_sse_recovers_references_and_settles_without_user_return(
    db_session_factory, monkeypatch
):
    from app.models import ChattingHistory, MemberStageSettlement, VideoChatting
    from app.models.chatting.chat_stream_turn import ChatStreamTurn
    from app.services.character import chat_svc
    from tests.test_call_finalization_worker import snapshot

    async with db_session_factory() as db:
        f, identity, call = await seed(db)
        room = await db.scalar(select(ChattingRoom))
        admitted = await ChatStreamLedger.admit(
            db,
            member_id=identity.member_id,
            character_id=identity.character_id,
            chatting_room_id=room.id,
            client_message_id="lost-final-turn",
            user_message="hello",
        )
        await f.bind_admitted_run(db, turn_id=admitted.turn.id, identity=identity)
        await db.commit()
        turn_id, call_id = admitted.turn.id, call.id

    async def generation(chat, mid, rid, client_message_id):
        assert (mid, rid, client_message_id) == (
            identity.member_id, identity.run_id, "lost-final-turn"
        )
        return 200, {
            "runId": rid, "clientMessageId": client_message_id,
            "generationJobId": "job-lost", "turnNo": 10, "attempt": 1,
            "executionMode": "inline", "status": "ready", "userMessage": "hello",
            "terminal": {
                "eventId": 55, "eventType": "output_ready",
                "occurredAt": NOW.isoformat(),
                "data": {"segments": [{"text": "Only stored in Chat"}]},
            },
        }

    async def read(*args, **kwargs):
        body = await snapshot(db_session_factory, identity)
        body["turn"] = {"used": 10, "remaining": 0}
        return body

    finalized = []

    async def finalize(chat, mid, rid):
        finalized.append(rid)
        return chat_svc.Settlement(
            True, run_id=rid, stage_uid=identity.stage_uid
        )

    monkeypatch.setattr(chat_svc, "generation_result", generation)
    monkeypatch.setattr(chat_svc, "_run_body", read)
    monkeypatch.setattr(chat_svc, "finalize_run", finalize)
    # No accepted/terminal SSE frame or subsequent user request is delivered.
    assert await worker.run_one_due(make_chat(), db_session_factory)
    async with db_session_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.status == "completed" and turn.user_message == ""
        history = list(await db.scalars(select(ChattingHistory)))
        assert len(history) == 2
        assert all(row.content is None and row.chat_stream_turn_id == turn_id for row in history)
        assert (await db.get(ChatRunFinalization, identity.run_id)).state == "succeeded"
        assert await db.scalar(select(MemberStageSettlement)) is not None
        assert (await db.get(VideoChatting, call_id)).status == "active"
    assert finalized == [identity.run_id]


async def test_automatic_lease_includes_bounded_source_lookup_budget(
    db_session_factory, monkeypatch
):
    from types import SimpleNamespace

    from app.services.chat_stream.retrieval import (
        MAX_LOOKUP_CONCURRENCY,
        MAX_RECONCILE_TURNS,
    )

    captured = []

    async def claim_due(db, **kwargs):
        captured.append(kwargs["lease_seconds"])

    monkeypatch.setattr(worker.f, "claim_due", claim_due)
    # The consumer reads which kinds have a due candidate before it claims one.
    # This test is about the lease budget the claim receives, so it just says an
    # end is waiting instead of seeding a run for it.
    async def due_kinds(db, *, now):
        return frozenset({"end"})

    monkeypatch.setattr(worker, "_due_kinds", due_kinds)
    monkeypatch.setattr(worker, "get_settings", lambda: SimpleNamespace(
        chat_svc_turn_timeout_seconds=45, chat_svc_timeout_seconds=30,
        chat_rest_wait_seconds=0.25, call_finalization_concurrency=2,
        db_pool_size=5, db_max_overflow=10,
        call_finalization_db_timeout_seconds=15, db_cleanup_timeout_seconds=8,
    ))
    assert not await worker.run_one_due(make_chat(), db_session_factory)
    batches = (MAX_RECONCILE_TURNS + MAX_LOOKUP_CONCURRENCY - 1) // MAX_LOOKUP_CONCURRENCY
    assert captured[0] >= batches * 30 + 3 * 45 + 30
