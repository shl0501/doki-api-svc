"""Independent PostgreSQL connections exercise durable claims and pair admission."""

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text

from app.config import get_settings
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services.chat_stream import reconcile_schedule as schedule
from app.services.chat_stream.ledger import (
    ChatStreamLedger,
    UnfinishedTurnCapacityExceeded,
)
from tests.integration.test_call_finalization_postgres import pg_factory as pg_factory
from tests.test_chat_stream_reconcile_schedule import bind_run
from tests.chat_clients import make_chat


async def test_sweep_deadline_drains_postgres_statement_before_reclaim(
    pg_factory, monkeypatch
):
    from app.services.character import chat_svc
    from app.services.chat_stream import retrieval
    from tests.test_chat_stream_reconcile_schedule import ready

    turn_id, _ = await bind_run(pg_factory)
    # 순서만 지키면 된다: 작업 마감(0.3) < DB 문장(0.7) < DB 제한(1.0), 점유는 1.85초.
    # 예전 값(0.06·0.14·0.2, 점유 0.37초)은 바쁜 CI 에서 두 번째 확인이 점유가 풀린 뒤에 닿아 실패했다.
    monkeypatch.setattr(get_settings(), "call_finalization_db_timeout_seconds", 1.0)
    monkeypatch.setattr(get_settings(), "db_cleanup_timeout_seconds", 0.2)
    monkeypatch.setattr(schedule, "execution_seconds", lambda: 0.3)
    monkeypatch.setattr(schedule, "SWEEP_SCHEDULING_MARGIN_SECONDS", 0.15)
    entered, drained = asyncio.Event(), asyncio.Event()
    after_cancel = []
    real_persist = retrieval.persist_terminal_attempt

    async def slow_persist(factory, *args, **kwargs):
        async with factory() as db:
            entered.set()
            try:
                await db.execute(text("SELECT pg_sleep(0.7)"))
            finally:
                drained.set()
            after_cancel.append("must not continue after DB drain")

    async def lookup(chat, mid, rid, client_id):
        return ready(client_id)

    monkeypatch.setattr(chat_svc, "generation_result", lookup)
    monkeypatch.setattr(retrieval, "persist_terminal_attempt", slow_persist)
    owner = asyncio.create_task(
        retrieval.reconcile_turns_detailed(make_chat(), pg_factory, turn_ids=[turn_id], strict=False)
    )
    await asyncio.wait_for(entered.wait(), 5)
    filters = schedule.conditions(turn_ids=[turn_id])
    assert not await schedule.claim(pg_factory, filters, targeted=True)
    result = await asyncio.wait_for(owner, 5)
    assert result.unfinished and result.next_due is None
    assert drained.is_set() and not after_cancel
    assert not await schedule.claim(pg_factory, filters, targeted=True)
    monkeypatch.setattr(retrieval, "persist_terminal_attempt", real_persist)
    # The 300 ms fault window above proves cancellation and lease exclusion.
    # Healthy recovery needs a separate finite budget, not that injected deadline.
    monkeypatch.setattr(schedule, "execution_seconds", lambda: 1.0)
    # What this pins is an order, not a duration: the cancelled owner drained its
    # PostgreSQL statement before returning, so the lease is the only thing left
    # to expire. Polling for PostgreSQL's own clock keeps a loaded machine from
    # turning that order into a failure, which one margin sleep used to do.
    async with pg_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.reconcile_lease_until is not None
    async with asyncio.timeout(10):
        while (
            await retrieval.reconcile_turns_detailed(make_chat(), pg_factory, turn_ids=[turn_id])
        ).unfinished:
            await asyncio.sleep(0.02)


async def test_closure_barrier_serializes_admission_and_fences_prebind_owner(
    pg_factory,
):
    from app.errors import DomainError
    from app.models.chatting.chatting_room import ChattingRoom
    from tests.services.test_call_finalization import seed

    async with pg_factory() as db:
        f, identity, _ = await seed(db)
        room_id = await db.scalar(select(ChattingRoom.id))
        old = await ChatStreamLedger.admit(
            db,
            member_id=identity.member_id,
            character_id=identity.character_id,
            chatting_room_id=room_id,
            client_message_id="prebind",
            user_message="pending",
        )
        old_id = old.turn.id
        await f.request_run(db, run_id=identity.run_id)
        claim = await f.claim_due(db, now=datetime.now(UTC), lease_seconds=90)
        await db.commit()

    async def admit():
        async with pg_factory() as db:
            with pytest.raises(DomainError) as error:
                await ChatStreamLedger.admit(
                    db,
                    member_id=identity.member_id,
                    character_id=identity.character_id,
                    chatting_room_id=room_id,
                    client_message_id="racing-close",
                    user_message="pending",
                )
            assert error.value.status_code == 409

    async with pg_factory() as barrier:
        assert await f.begin_closed_reconciliation(
            barrier, claim=claim, now=datetime.now(UTC), judged=True
        )
        waiter = asyncio.create_task(admit())
        # A separate connection cannot cross the uncommitted pair barrier.
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(asyncio.shield(waiter), timeout=0.05)
        await barrier.commit()
    await asyncio.wait_for(waiter, 2)
    async with pg_factory() as db:
        with pytest.raises(DomainError):
            await f.bind_admitted_run(db, turn_id=old_id, identity=identity)
        turn = await db.get(ChatStreamTurn, old_id)
        assert turn.status == "failed" and turn.chat_svc_run_id is None


async def test_claim_is_shared_and_expired_owner_is_fenced(pg_factory, monkeypatch):
    turn_id, _ = await bind_run(pg_factory)
    # CI can pause between DB operations. Keep the new owner's lease alive;
    # expire only the old persisted claim explicitly below.
    monkeypatch.setattr(schedule, "lease_seconds", lambda: 30)
    filters = schedule.conditions(turn_ids=[turn_id])
    claims = await asyncio.gather(
        schedule.claim(pg_factory, filters), schedule.claim(pg_factory, filters)
    )
    assert sorted(map(len, claims)) == [0, 1]
    old = next(rows[0] for rows in claims if rows)
    assert not await schedule.claim(pg_factory, filters, targeted=True)
    # Persist an expired lease in a separate session. The next claim still uses
    # PostgreSQL's clock, without a fragile sleep on a busy CI runner.
    async with pg_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        expired = datetime(1970, 1, 1, tzinfo=UTC)
        turn.reconcile_lease_until = expired
        turn.reconcile_available_at = expired
        await db.commit()
    current = (await schedule.claim(pg_factory, filters))[0]
    await schedule.defer(pg_factory, old, missing=True)
    async with pg_factory() as db:
        turn = await db.get(ChatStreamTurn, turn_id)
        assert turn.reconcile_claim_token == current.reconcile_claim_token
        assert turn.reconcile_miss_count == 0
    await schedule.defer(pg_factory, current, missing=True)
    assert not await schedule.claim(pg_factory, filters)
    assert (await schedule.summary(pg_factory, filters)).unfinished


async def test_locked_reference_does_not_block_an_independent_due_row(pg_factory):
    turn_id, room_id = await bind_run(pg_factory)
    async with pg_factory() as db:
        first = await db.get(ChatStreamTurn, turn_id)
        second = ChatStreamTurn(
            member_id=first.member_id,
            character_id=first.character_id,
            chatting_room_id=room_id,
            client_message_id="second",
            user_message="pending",
            chat_svc_run_id="run",
            status="pending",
        )
        db.add(second)
        await db.commit()
        second_id = second.id
    async with pg_factory() as locked:
        await locked.scalar(
            select(ChatStreamTurn).where(ChatStreamTurn.id == turn_id).with_for_update()
        )
        rows = await asyncio.wait_for(
            schedule.claim(pg_factory, schedule.conditions(run_id="run")), 2
        )
        assert [row.id for row in rows] == [second_id]
        await locked.rollback()


@pytest.mark.parametrize("retry", [False, True])
async def test_pair_lock_serializes_last_budget_slot_and_failed_retry(
    pg_factory, monkeypatch, retry
):
    turn_id, room_id = await bind_run(pg_factory)
    monkeypatch.setattr(get_settings(), "chat_stream_max_unfinished_per_pair", 2)
    async with pg_factory() as db:
        first = await db.get(ChatStreamTurn, turn_id)
        member_id, character_id = first.member_id, first.character_id
        failed_id = None
        if retry:
            failed = ChatStreamTurn(
                member_id=member_id,
                character_id=character_id,
                chatting_room_id=room_id,
                client_message_id="failed",
                user_message="pending",
                status="failed",
                failure_code="ERROR",
                failure_retryable=True,
            )
            db.add(failed)
            await db.commit()
            failed_id = failed.id

    async def admit(client_id):
        async with pg_factory() as db:
            try:
                if client_id == "retry":
                    turn = await db.get(ChatStreamTurn, failed_id)
                    await ChatStreamLedger.mark_retry_submitted(db, turn=turn)
                else:
                    await ChatStreamLedger.admit(
                        db,
                        member_id=member_id,
                        character_id=character_id,
                        chatting_room_id=room_id,
                        client_message_id=client_id,
                        user_message="pending",
                    )
                await db.commit()
                return "admitted"
            except UnfinishedTurnCapacityExceeded:
                await db.rollback()
                return "capacity"

    results = await asyncio.gather(admit("new-a"), admit("retry" if retry else "new-b"))
    assert sorted(results) == ["admitted", "capacity"]
    async with pg_factory() as db:
        rows = list(
            await db.scalars(
                select(ChatStreamTurn).where(
                    ChatStreamTurn.status.in_(("pending", "streaming"))
                )
            )
        )
        assert len(rows) == 2
        replay = await ChatStreamLedger.admit(
            db,
            member_id=member_id,
            character_id=character_id,
            chatting_room_id=room_id,
            client_message_id="client-1",
            user_message="pending",
        )
        assert replay.turn.id == turn_id and not replay.created
