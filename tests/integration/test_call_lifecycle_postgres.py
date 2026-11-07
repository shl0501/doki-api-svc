"""Cross-connection lifecycle delivery/application fencing on disposable PostgreSQL."""

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update

from app.models import (
    ChatRunFinalization,
    ChattingHistory,
    ChattingRoom,
    MemberStageSettlement,
)
from app.services.chat_stream.ledger import ChatStreamLedger
from app.services.chat_stream.persistence import (
    TerminalPersistenceOutcome,
    persist_terminal_attempt,
)
from app.services.chat_stream.types import (
    GenerationExecutionMode,
    NormalizedStreamFrame,
)
from app.services.conversation import finalization as f
from app.services.conversation import finalization_lifecycle as lifecycle
from tests.integration.test_call_finalization_postgres import pg_factory as _pg_factory
from tests.services.test_call_finalization import seed
from tests.test_call_lifecycle_commands import completion_for, prepared
from tests.chat_clients import make_chat

pytestmark = pytest.mark.asyncio
pg_factory = _pg_factory


async def setup(factory):
    async with factory() as db:
        identity, call, _, body = await prepared(db)
        event = await completion_for(db, identity, body)
        await db.commit()
        return identity, call.id, event


async def claim(factory, event):
    async with factory() as db:
        value = await lifecycle.claim_completion(
            db, event=event, now=datetime.now(timezone.utc), lease_seconds=120
        )
        await db.commit()
        return value


async def test_independent_consumers_cannot_apply_same_completion_twice(pg_factory):
    identity, call_id, event = await setup(pg_factory)
    claims = await asyncio.gather(*(claim(pg_factory, event) for _ in range(4)))
    assert sum(value is not None for value, _ in claims) == 1
    winner = next(value for value, _ in claims if value is not None)
    async with pg_factory() as db:
        assert (
            await lifecycle.apply_completion(
                db, claim=winner, event=event, now=datetime.now(timezone.utc)
            )
            == "succeeded"
        )
        await db.commit()
    assert await claim(pg_factory, event) == (None, True)
    async with pg_factory() as db:
        assert (
            await db.scalar(select(func.count()).select_from(MemberStageSettlement))
            == 1
        )
        assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 1
        assert (await f.read_call_state(db, call_id=call_id)).completed


async def test_expired_completion_lease_fences_old_applier(pg_factory):
    identity, _, event = await setup(pg_factory)
    old, _ = await claim(pg_factory, event)
    async with pg_factory() as db:
        await db.execute(
            update(ChatRunFinalization)
            .where(ChatRunFinalization.run_id == identity.run_id)
            .values(lease_until=datetime.now(timezone.utc) - timedelta(seconds=1))
        )
        await db.commit()
    new, _ = await claim(pg_factory, event)
    assert new is not None and new.lease_token != old.lease_token
    async with pg_factory() as db:
        assert (
            await lifecycle.apply_completion(
                db, claim=old, event=event, now=datetime.now(timezone.utc)
            )
            == "lease_lost"
        )
        await db.commit()
    async with pg_factory() as db:
        assert (
            await lifecycle.apply_completion(
                db, claim=new, event=event, now=datetime.now(timezone.utc)
            )
            == "succeeded"
        )
        await db.commit()
        assert (
            await db.scalar(select(func.count()).select_from(MemberStageSettlement))
            == 1
        )


async def test_transaction_failure_rolls_back_business_effect_and_inbox_together(
    pg_factory,
):
    identity, _, event = await setup(pg_factory)
    current, _ = await claim(pg_factory, event)
    async with pg_factory() as db:
        assert (
            await lifecycle.apply_completion(
                db, claim=current, event=event, now=datetime.now(timezone.utc)
            )
            == "succeeded"
        )
        await db.rollback()  # a crash before commit leaves neither side visible
    async with pg_factory() as db:
        assert (
            await db.scalar(select(func.count()).select_from(MemberStageSettlement))
            == 0
        )
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert (
            row.lifecycle_applied_at is None and row.lifecycle_ack_pending_token is None
        )
        assert (
            await lifecycle.apply_completion(
                db, claim=current, event=event, now=datetime.now(timezone.utc)
            )
            == "succeeded"
        )
        await db.commit()
    assert await claim(pg_factory, event) == (None, True)


async def test_completion_waiting_for_call_does_not_hold_run_lock(pg_factory):
    import sqlalchemy as sa
    from app.models import VideoChatting

    identity, call_id, event = await setup(pg_factory)
    current, _ = await claim(pg_factory, event)
    reached_call_lock = asyncio.Event()
    engine = pg_factory.kw["bind"]

    def before_execute(_conn, _cursor, statement, _params, _context, _many):
        if "FROM video_chatting" in statement and "FOR UPDATE" in statement:
            reached_call_lock.set()

    async with pg_factory() as blocker:
        await blocker.scalar(
            select(VideoChatting).where(VideoChatting.id == call_id).with_for_update()
        )
        sa.event.listen(engine.sync_engine, "before_cursor_execute", before_execute)

        async def apply():
            async with pg_factory() as db:
                result = await lifecycle.apply_completion(
                    db, claim=current, event=event, now=datetime.now(timezone.utc)
                )
                await db.commit()
                return result

        task = asyncio.create_task(apply())
        try:
            await asyncio.wait_for(reached_call_lock.wait(), 2)
            async with pg_factory() as probe:
                # A worker claiming a run must stay independent of a blocked call
                # writer; taking the run first introduces the reverse lock edge.
                assert (
                    await probe.scalar(
                        select(ChatRunFinalization.run_id)
                        .where(ChatRunFinalization.run_id == identity.run_id)
                        .with_for_update(nowait=True)
                    )
                    == identity.run_id
                )
        finally:
            sa.event.remove(engine.sync_engine, "before_cursor_execute", before_execute)
            await blocker.rollback()
            await asyncio.wait_for(task, 3)


async def test_committed_completion_reclaims_expired_ack_without_reapplying_effects(
    pg_factory, monkeypatch
):
    from app.services.character import chat_svc_lifecycle as transport

    identity, _, original = await setup(pg_factory)
    current, _ = await claim(pg_factory, original)
    async with pg_factory() as db:
        assert await lifecycle.apply_completion(
            db,
            claim=current,
            event=original,
            now=datetime.now(timezone.utc),
        ) == "succeeded"
        await db.commit()  # A restart here leaves business effects plus pending ACK.

    async with pg_factory() as db:
        pending = await lifecycle.pending_acknowledgements(db)
        assert pending == (original.acknowledgement(),)
        settlement_count = await db.scalar(
            select(func.count()).select_from(MemberStageSettlement)
        )
        history_count = await db.scalar(
            select(func.count()).select_from(ChattingHistory)
        )

    reclaimed = original.model_copy(update={"claimToken": uuid4()})
    claims = 0
    ack_sent = False
    ack_committed = asyncio.Event()
    acknowledgements = []
    expired_ack_seen = asyncio.Event()

    async def claim_completions(chat, *, limit):
        nonlocal claims
        assert limit == 20
        await expired_ack_seen.wait()
        claims += 1
        return (reclaimed,) if claims == 1 else ()

    async def acknowledge_references(chat, references):
        nonlocal ack_sent
        acknowledgements.append(tuple(references))
        reference = references[0]
        if reference["claimToken"] == str(original.claimToken):
            expired_ack_seen.set()
            return ()  # The original remote lease expired before this fresh process.
        assert reference == reclaimed.acknowledgement()
        ack_sent = True
        return (reference["operationId"],)

    original_flush = lifecycle.flush_acknowledgements

    async def flush_acknowledgements(chat, session_factory):
        await original_flush(chat, session_factory)
        if ack_sent:
            ack_committed.set()

    monkeypatch.setattr(transport, "claim_completions", claim_completions)
    monkeypatch.setattr(transport, "acknowledge_references", acknowledge_references)
    monkeypatch.setattr(lifecycle, "flush_acknowledgements", flush_acknowledgements)
    consumer = asyncio.create_task(
        lifecycle.consume_completions(make_chat(), pg_factory, poll_seconds=0.01)
    )
    ack_consumer = asyncio.create_task(lifecycle.consume_completion_acks(make_chat(), pg_factory, poll_seconds=0.01))
    try:
        await asyncio.wait_for(ack_committed.wait(), 10)
    finally:
        consumer.cancel()
        ack_consumer.cancel()
        await asyncio.gather(consumer, ack_consumer, return_exceptions=True)

    # 받아들여지지 않은 옛 ACK 는 다음 폴링에서 다시 나갈 수 있다(정상 재시도). 바쁜 CI 에서는
    # 새 claim 이 자리를 잡기 전에 한 번 더 나가 '정확히 한 번'을 요구하던 단언이 깨졌다.
    # 지키는 것: 옛 것이 먼저 거절됐고, 새 것은 마지막에 딱 한 번 나갔다.
    assert acknowledgements[0] == (original.acknowledgement(),)
    assert acknowledgements[-1] == (reclaimed.acknowledgement(),)
    assert all(sent == (original.acknowledgement(),) for sent in acknowledgements[:-1])
    async with pg_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.lifecycle_ack_pending_token is None
        assert row.lifecycle_acknowledged_at is not None
        assert row.lifecycle_result_digest == original.resultDigest
        assert (
            await db.scalar(select(func.count()).select_from(MemberStageSettlement))
            == settlement_count
            == 1
        )
        assert (
            await db.scalar(select(func.count()).select_from(ChattingHistory))
            == history_count
            == 1
        )


async def test_settled_completion_waits_for_local_generation_terminal_then_applies_once(
    pg_factory, monkeypatch
):
    from app.services.character import chat_svc_lifecycle as transport
    from app.services.chat_stream.reconcile_schedule import SweepResult
    from app.services.conversation import finalization_worker as worker

    async with pg_factory() as db:
        _, identity, call = await seed(db)
        room = await db.scalar(select(ChattingRoom))
        admitted = await ChatStreamLedger.admit(
            db,
            member_id=identity.member_id,
            character_id=identity.character_id,
            chatting_room_id=room.id,
            client_message_id="accepted-before-local-terminal",
            user_message="accepted input",
            video_chatting_id=call.id,
        )
        await f.bind_admitted_run(db, turn_id=admitted.turn.id, identity=identity)
        await ChatStreamLedger.record_accepted(
            db,
            turn_id=admitted.turn.id,
            event_id=1,
            generation_job_id="inline-accepted-job",
            attempt=1,
            execution_mode=GenerationExecutionMode.INLINE,
        )
        await f.request_call_end(
            db,
            member_id=identity.member_id,
            call_id=call.id,
            now=datetime.now(timezone.utc),
        )
        sender = await f.claim_due(
            db, now=datetime.now(timezone.utc), lease_seconds=120
        )
        body = await lifecycle.prepare_command(
            db,
            claim=sender,
            command_kind="FINALIZE",
            now=datetime.now(timezone.utc),
        )
        event = await completion_for(db, identity, body)
        await db.commit()
        turn_id = admitted.turn.id

    async def reconciled(*_args, **_kwargs):
        return SweepResult(False, None)

    releases = []

    async def release_references(chat, references):
        releases.append(tuple(references))
        async with pg_factory() as db:
            row = await db.get(ChatRunFinalization, identity.run_id)
            assert row.state == "pending"
            assert row.last_error_code == "GENERATION_PENDING"
            assert row.lease_token is None
            assert row.lifecycle_result_digest is None
            assert row.lifecycle_ack_pending_token is None
            assert await db.scalar(
                select(func.count()).select_from(MemberStageSettlement)
            ) == 0
            assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 0
        return tuple(reference["operationId"] for reference in references)

    monkeypatch.setattr(worker, "_completed_turns_available", reconciled)
    monkeypatch.setattr(transport, "release_references", release_references)
    assert not await lifecycle._process_completion(make_chat(), pg_factory, event)
    assert releases == []
    async with pg_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.lifecycle_result_digest is None
        assert row.lifecycle_applied_at is None
        assert row.lifecycle_ack_pending_token is None
        assert row.settlement is None
        assert await db.scalar(
            select(func.count()).select_from(MemberStageSettlement)
        ) == 0
        assert await db.scalar(select(func.count()).select_from(ChattingHistory)) == 0

    terminal = NormalizedStreamFrame(
        raw=b"terminal",
        event="output_ready",
        event_id=2,
        generation_job_id="inline-accepted-job",
        attempt=1,
        terminal=True,
        data={
            "generationJobId": "inline-accepted-job",
            "turnNo": 1,
            "attempt": 1,
            "segments": [{"segmentId": "terminal-segment", "text": "terminal output"}],
        },
    )
    persisted = await persist_terminal_attempt(
        pg_factory,
        turn_id,
        terminal,
        occurred_at=datetime.now(timezone.utc),
        run_id=identity.run_id,
        execution_mode=GenerationExecutionMode.INLINE,
    )
    assert persisted.persistence is TerminalPersistenceOutcome.NEW
    async with pg_factory() as db:
        terminal_history_count = await db.scalar(
            select(func.count()).select_from(ChattingHistory)
        )
        assert terminal_history_count == 2

    async with pg_factory() as db:
        pending = await lifecycle.pending_completions(db, now=datetime.now(timezone.utc))
    assert pending == (event,)
    reclaimed = pending[0]  # Resume saved proof; no remote reclaim is necessary.
    assert await lifecycle._process_completion(make_chat(), pg_factory, reclaimed, received=True)
    assert releases == []

    async with pg_factory() as db:
        row = await db.get(ChatRunFinalization, identity.run_id)
        assert row.lifecycle_result_digest == reclaimed.resultDigest
        assert row.lifecycle_ack_pending_token == reclaimed.claimToken
        assert await db.scalar(
            select(func.count()).select_from(MemberStageSettlement)
        ) == 1
        assert (
            await db.scalar(select(func.count()).select_from(ChattingHistory))
            == terminal_history_count + 1
        )
        await lifecycle.mark_acknowledged(
            db,
            acknowledgement=reclaimed.acknowledgement(),
            now=datetime.now(timezone.utc),
        )
        await db.commit()
        assert not await lifecycle.pending_acknowledgements(db)
