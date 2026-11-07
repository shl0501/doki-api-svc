"""Dispatch selection and session claims against a disposable PostgreSQL.

The claim race is the point: two consumers reading the same due candidate must
still leave exactly one owner executing it. The candidate read takes no lock, so
the only thing standing between two consumers and a double send is the claim's
own `FOR UPDATE SKIP LOCKED` and the lease fence, and both are exercised here on
the real engine rather than on SQLite.
"""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.models import CallFinalizationIntent
from app.models.chatting.chat_run_finalization import ChatRunFinalization
from app.services.character import chat_svc
from app.services.conversation import call_session as s
from app.services.conversation import finalization as f
from app.services.conversation import finalization_worker as w
from app.services.conversation.finalization_types import AttemptOutcome, RunIdentity
from tests.integration.test_call_finalization_postgres import pg_factory as _pg_factory
from tests.services.test_call_session import unbound
from tests.chat_clients import make_chat, same_chat

pg_factory = _pg_factory
pytestmark = pytest.mark.asyncio


async def seeded(factory):
    async with factory() as db:
        _, identity, call, request = await unbound(db)
        await db.commit()
    return identity, call.id, request


async def session_due(factory, call_id, request):
    async with factory() as db:
        await s.prepare_call_session_request(db, call_id=call_id, request=request)
        await db.commit()


async def run_due(factory, identity, run_id, *, end, at=None):
    async with factory() as db:
        if await db.get(ChatRunFinalization, run_id) is None:
            await f.register_run(
                db,
                identity=RunIdentity(
                    run_id,
                    identity.member_id,
                    identity.character_id,
                    identity.stage_uid,
                ),
            )
        await f.request_run(db, run_id=run_id, force=end, turn_no=None if end else 1)
        if at is not None:
            (await db.get(ChatRunFinalization, run_id)).available_at = at
        await db.commit()
    return run_id


def selection_only(monkeypatch):
    picked = []

    async def session(chat, factory, claim):
        picked.append(("session", claim.call_id))
        return True

    async def run(chat, factory, claim):
        picked.append(
            (
                "end" if claim.force_finalize or claim.close_without_settlement else "check",
                claim.identity.run_id,
            )
        )
        return AttemptOutcome.SUCCEEDED

    monkeypatch.setattr(w, "process_call_session", session)
    monkeypatch.setattr(w, "process_claim", run)
    return picked


async def test_two_consumers_reading_one_due_call_leave_exactly_one_owner_executing(
    pg_factory, monkeypatch
):
    """Both consumers see the same candidate; a barrier makes that simultaneous.

    The read publishes no ownership, so this is exactly the case the durable claim
    has to settle. One consumer sends, the other finds nothing and returns.
    """
    identity, call_id, request = await seeded(pg_factory)
    await session_due(pg_factory, call_id, request)
    sent = []

    class Response:
        status_code = 201

        def json(self):
            return {"runId": identity.run_id}

    class Rest:
        configured = True
        session_path = staticmethod(chat_svc.ChatSvcRest.session_path)

        async def post(self, path, **kwargs):
            sent.append(kwargs.get("extra_headers", {}).get("Idempotency-Key"))
            return Response()

    async def resolve(chat, member_id, character_id, run_id):
        return identity

    chat = same_chat(Rest())
    monkeypatch.setattr(chat_svc, "resolve_run_identity", resolve)
    monkeypatch.setattr(w, "_worker_for", lambda _: None)

    # Both consumers read candidates at the same instant, so neither can be said
    # to have gone first. Only the claim decides.
    barrier = asyncio.Barrier(2)
    real_due_kinds = w._due_kinds

    async def due_kinds(db, *, now):
        await barrier.wait()
        return await real_due_kinds(db, now=now)

    monkeypatch.setattr(w, "_due_kinds", due_kinds)

    results = await asyncio.wait_for(
        asyncio.gather(w.run_one_due(chat, pg_factory), w.run_one_due(chat, pg_factory)), 20
    )
    assert sorted(results) == [False, True]
    assert len(sent) == 1
    async with pg_factory() as db:
        intent = await db.get(CallFinalizationIntent, call_id)
        assert intent.run_id == identity.run_id
        assert intent.session_attempt_count == 1
        assert intent.session_claim_token is None

async def test_concurrent_passes_take_different_kinds_instead_of_one_kind_twice(
    pg_factory, monkeypatch
):
    """Alternation has to hold when the passes overlap, which is the only case
    that ships.

    A barrier in the candidate read makes all three passes choose in the same
    window, which is exactly when a rotation that only advanced after its claim
    returned would hand every pass the same kind. Each pass takes its turn when
    it chooses, so the three choices are distinct in every interleaving. The
    guarantee is about the turn, not the outcome: a reserved kind that runs out
    before the claim reaches it still falls through to another kind.
    """
    identity, call_id, request = await seeded(pg_factory)
    await session_due(pg_factory, call_id, request)
    for index in range(3):
        await run_due(pg_factory, identity, f"check-{index}", end=False)
        await run_due(pg_factory, identity, f"end-{index}", end=True)
    picked = selection_only(monkeypatch)
    monkeypatch.setattr(w, "_worker_for", lambda _: None)

    passes = len(w.DISPATCH_KINDS)
    barrier = asyncio.Barrier(passes)
    real_due_kinds = w._due_kinds

    async def due_kinds(db, *, now):
        waiting = await real_due_kinds(db, now=now)
        await barrier.wait()
        return waiting

    monkeypatch.setattr(w, "_due_kinds", due_kinds)
    results = await asyncio.wait_for(
        asyncio.gather(*(w.run_one_due(make_chat(), pg_factory) for _ in range(passes))), 20
    )
    assert results == [True] * passes
    kinds = [kind for kind, _ in picked]
    assert sorted(kinds) == sorted(w.DISPATCH_KINDS)


async def test_a_consumer_whose_lease_expired_cannot_bind_over_the_replacement(
    pg_factory,
):
    """Fencing survives the selection change: only the live lease may commit."""
    identity, call_id, request = await seeded(pg_factory)
    await session_due(pg_factory, call_id, request)
    async with pg_factory() as db:
        first = await s.claim_due_call_session(db, now=w.now(), lease_seconds=0.001)
        await db.commit()
    await asyncio.sleep(0.01)
    async with pg_factory() as db:
        second = await s.claim_due_call_session(db, now=w.now(), lease_seconds=90)
        await db.commit()
    assert first is not None and second is not None
    assert second.attempt_count == first.attempt_count + 1
    assert second.idempotency_key == first.idempotency_key
    async with pg_factory() as db:
        assert not await s.finish_call_session_bind(
            db, claim=first, identity=identity, now=w.now()
        )
        assert await s.finish_call_session_bind(
            db, claim=second, identity=identity, now=w.now()
        )
        await db.commit()
    async with pg_factory() as db:
        assert (await db.get(CallFinalizationIntent, call_id)).run_id == identity.run_id


async def test_a_due_end_is_not_queued_behind_older_due_checks_on_postgres(
    pg_factory, monkeypatch
):
    identity, _, _ = await seeded(pg_factory)
    base = datetime.now(timezone.utc) - timedelta(minutes=5)
    for index in range(4):
        await run_due(
            pg_factory, identity, f"check-{index}", end=False,
            at=base + timedelta(seconds=index),
        )
    await run_due(
        pg_factory, identity, "run-end", end=True, at=base + timedelta(minutes=1)
    )
    picked = selection_only(monkeypatch)
    monkeypatch.setattr(w, "_worker_for", lambda _: None)
    for _ in range(3):
        assert await w.run_one_due(make_chat(), pg_factory)
    kinds = [kind for kind, _ in picked]
    assert kinds.index("end") == 0
    assert [name for kind, name in picked if kind == "check"] == ["check-0", "check-1"]


async def test_the_candidate_read_reports_exactly_the_kinds_the_claims_can_take(
    pg_factory,
):
    identity, call_id, request = await seeded(pg_factory)
    async with pg_factory() as db:
        assert await w._due_kinds(db, now=await f.database_now(db, w.now())) == frozenset()
    await session_due(pg_factory, call_id, request)
    await run_due(pg_factory, identity, "run-end", end=True)
    await run_due(pg_factory, identity, "run-check", end=False)
    async with pg_factory() as db:
        assert await w._due_kinds(
            db, now=await f.database_now(db, w.now())
        ) == frozenset({"session", "end", "check"})
    async with pg_factory() as db:
        assert await f.claim_due(db, now=w.now(), lease_seconds=90, kind="end") is not None
        await db.commit()
    async with pg_factory() as db:
        assert await w._due_kinds(
            db, now=await f.database_now(db, w.now())
        ) == frozenset({"session", "check"})
    async with pg_factory() as db:
        check = await f.claim_due(db, now=w.now(), lease_seconds=90, kind="check")
        assert check is not None and check.identity.run_id == "run-check"
        await db.commit()
    async with pg_factory() as db:
        assert await w._due_kinds(
            db, now=await f.database_now(db, w.now())
        ) == frozenset({"session"})


async def test_an_end_requested_before_the_session_was_ever_sent_is_not_dispatched(
    pg_factory,
):
    """A call already asked to end must not have a run opened for it afterwards."""
    identity, call_id, request = await seeded(pg_factory)
    await session_due(pg_factory, call_id, request)
    async with pg_factory() as db:
        intent = await db.get(CallFinalizationIntent, call_id)
        intent.end_requested_at = datetime.now(timezone.utc)
        await db.commit()
    async with pg_factory() as db:
        assert await w._due_kinds(db, now=await f.database_now(db, w.now())) == frozenset()
        assert await s.claim_due_call_session(db, now=w.now(), lease_seconds=90) is None
        await db.commit()
    assert not await w.run_one_due(make_chat(), pg_factory)
