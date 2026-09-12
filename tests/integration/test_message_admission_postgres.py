"""Dedicated disposable PostgreSQL only; never uses the application DATABASE_URL."""

import asyncio
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.models import CallFinalizationIntent, ChatRunFinalization
from app.models.chatting.chat_stream_turn import ChatStreamTurn
from app.services.chat_stream.admission import admit_bound_message
from app.services.conversation import finalization as f
from tests.integration.test_call_finalization_postgres import pg_factory as pg_factory
from tests.test_message_admission import bound_call, body

pytestmark = pytest.mark.asyncio


async def prepared(factory, monkeypatch):
    async with factory() as db:
        identity, call, character = await bound_call(db, monkeypatch)
        handle = character.handle
        await db.commit()
    return identity, call.id, handle


async def turn_rows(factory):
    async with factory() as db:
        return list(await db.scalars(select(ChatStreamTurn)))


async def test_two_concurrent_admissions_of_one_client_id_leave_one_durable_turn(
    pg_factory, monkeypatch
):
    identity, _, handle = await prepared(pg_factory, monkeypatch)
    started = asyncio.Barrier(2)

    async def admit():
        async with pg_factory() as db:
            await started.wait()
            result = await admit_bound_message(
                db, member_id=identity.member_id, character_ref=handle, body=body()
            )
            if result is not None:
                await db.commit()
            else:
                await db.rollback()
            return result

    first, second = await asyncio.gather(admit(), admit())

    admitted = [result for result in (first, second) if result is not None]
    assert len(admitted) == 1
    rows = await turn_rows(pg_factory)
    assert len(rows) == 1
    assert rows[0].chat_svc_run_id == identity.run_id
    assert rows[0].id == admitted[0].binding.turn_id


async def test_an_end_barrier_committed_first_blocks_the_new_admission(
    pg_factory, monkeypatch
):
    identity, call_id, handle = await prepared(pg_factory, monkeypatch)
    async with pg_factory() as db:
        intent = await db.get(CallFinalizationIntent, call_id)
        intent.end_requested_at = datetime.now(timezone.utc)
        await db.commit()

    async with pg_factory() as db:
        with pytest.raises(HTTPException) as error:
            await admit_bound_message(
                db, member_id=identity.member_id, character_ref=handle, body=body()
            )
        await db.rollback()

    assert error.value.status_code == 409
    assert await turn_rows(pg_factory) == []


async def test_an_end_that_arrives_after_the_admission_commit_keeps_the_turn(
    pg_factory, monkeypatch
):
    identity, call_id, handle = await prepared(pg_factory, monkeypatch)
    async with pg_factory() as db:
        admission = await admit_bound_message(
            db, member_id=identity.member_id, character_ref=handle, body=body()
        )
        assert admission is not None
        await db.commit()

    async with pg_factory() as db:
        intent = await db.get(CallFinalizationIntent, call_id)
        intent.end_requested_at = datetime.now(timezone.utc)
        await db.commit()

    rows = await turn_rows(pg_factory)
    assert [row.id for row in rows] == [admission.binding.turn_id]
    # A later end must still stop the next message, not retroactively undo this one.
    async with pg_factory() as db:
        with pytest.raises(HTTPException):
            await admit_bound_message(
                db,
                member_id=identity.member_id,
                character_ref=handle,
                body=body(client_message_id="client-2"),
            )
        await db.rollback()


async def test_a_closed_run_is_refused_even_while_the_call_looks_active(
    pg_factory, monkeypatch
):
    identity, _, handle = await prepared(pg_factory, monkeypatch)
    async with pg_factory() as db:
        run = await db.get(ChatRunFinalization, identity.run_id)
        run.close_without_settlement = True
        await db.commit()

    async with pg_factory() as db:
        with pytest.raises(HTTPException):
            await admit_bound_message(
                db, member_id=identity.member_id, character_ref=handle, body=body()
            )
        await db.rollback()
    assert await turn_rows(pg_factory) == []


async def test_a_held_admission_does_not_serialize_a_different_pair(
    pg_factory, monkeypatch
):
    """The admission takes the pair lock only, so another pair never queues on it."""
    identity, _, handle = await prepared(pg_factory, monkeypatch)
    async with pg_factory() as holder:
        held = await admit_bound_message(
            holder, member_id=identity.member_id, character_ref=handle, body=body()
        )
        assert held is not None
        # The first admission still holds its pair lock and its uncommitted turn.
        async with pg_factory() as other:
            await asyncio.wait_for(
                f.lock_pair(other, identity.member_id + 1000, identity.character_id),
                timeout=5,
            )
            await other.commit()
        # The same pair must still queue behind the open transaction.
        async with pg_factory() as same:
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(
                    f.lock_pair(same, identity.member_id, identity.character_id),
                    timeout=1,
                )
            await same.rollback()
        await holder.commit()

    async with pg_factory() as db:
        assert await db.scalar(select(func.count()).select_from(ChatStreamTurn)) == 1


async def test_the_admission_returns_its_connection_before_any_network_call(
    pg_factory, monkeypatch
):
    """The route commits and closes before the upstream POST; nothing is held."""
    identity, _, handle = await prepared(pg_factory, monkeypatch)
    pool = pg_factory.kw["bind"].pool
    async with pg_factory() as db:
        admission = await admit_bound_message(
            db, member_id=identity.member_id, character_ref=handle, body=body()
        )
        assert admission is not None
        await db.commit()
    assert pool.checkedout() == 0


async def test_pair_lock_order_lets_the_end_win_when_it_commits_first(
    pg_factory, monkeypatch
):
    identity, call_id, handle = await prepared(pg_factory, monkeypatch)
    end_locked = asyncio.Event()
    admission_result = {}

    async def end_call():
        async with pg_factory() as db:
            await f.lock_pair(db, identity.member_id, identity.character_id)
            end_locked.set()
            await asyncio.sleep(0.2)
            intent = await db.get(CallFinalizationIntent, call_id)
            intent.end_requested_at = datetime.now(timezone.utc)
            await db.commit()

    async def admit():
        await end_locked.wait()
        async with pg_factory() as db:
            try:
                admission_result["value"] = await admit_bound_message(
                    db, member_id=identity.member_id, character_ref=handle, body=body()
                )
                await db.commit()
            except HTTPException as error:
                admission_result["error"] = error.status_code
                await db.rollback()

    await asyncio.gather(end_call(), admit())

    # The admission waited for the pair lock, so it observed the committed end.
    assert admission_result.get("error") == 409
    assert await turn_rows(pg_factory) == []
