"""Which kind of command a freed dispatch slot takes, and what a request waited on.

When a request sits in binding wait, the reason has to name an owner, so the wait
is split by measured time into the barrier of an earlier call, the API's own
dispatch delay, the two remote waits on Chat and the bind transaction. The stall
reproductions here show which kind of command takes the next freed dispatch slot
when every consumer is held inside one real operation.

Nothing here sleeps to make an assertion true. A consumer that must not claim is
one that is blocked inside a gated attempt, and a claim that must happen is
awaited on the event the claim itself sets.
"""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models import MemberCharacter, VideoChatting
from app.models.chatting.chat_run_finalization import ChatRunFinalization
from app.services.character import chat_svc
from app.services.common import command_stages
from app.services.conversation import call_session as s
from app.services.conversation import finalization as f
from app.services.conversation import finalization_worker as w
from app.services.conversation.finalization_types import AttemptOutcome, RunIdentity
from tests.services.test_call_session import unbound

# Concurrent consumers need independent SQLite connections; the shared in-memory
# connection would serialise the very overlap these tests are about.
pytestmark = [pytest.mark.asyncio, pytest.mark.independent_transactions]

# The default fixed consumer count (CALL_FINALIZATION_CONCURRENCY). The point of
# these tests is which kind a returned slot takes, so the smallest set that can
# be fully occupied is the clearest one.
CONSUMERS = 2


async def seeded(factory):
    async with factory() as db:
        _, identity, call, request = await unbound(db)
        await db.commit()
    return identity, call.id, request


async def session_due(factory, call_id, request):
    async with factory() as db:
        await s.prepare_call_session_request(db, call_id=call_id, request=request)
        await db.commit()


async def another_call_session_due(factory, identity, request):
    async with factory() as db:
        pair = await db.scalar(select(MemberCharacter))
        call = VideoChatting(
            member_id=identity.member_id,
            character_id=identity.character_id,
            member_character_id=pair.id,
            status="active",
            started_at=datetime.now(timezone.utc),
            mission_stage=1,
        )
        db.add(call)
        await db.flush()
        await f.create_call_intent(db, call_id=call.id)
        await s.prepare_call_session_request(db, call_id=call.id, request=request)
        await db.commit()
        return call.id


async def run_due(factory, identity, run_id, *, end, at=None):
    """One durable run made due as an end (exit requested) or a check."""
    async with factory() as db:
        if await db.get(ChatRunFinalization, run_id) is None:
            await f.register_run(
                db,
                identity=RunIdentity(
                    run_id,
                    identity.member_id,
                    identity.character_id,
                    identity.stage_uid,
                    identity.affinity_base,
                ),
            )
        await f.request_run(db, run_id=run_id, force=end, turn_no=None if end else 1)
        row = await db.get(ChatRunFinalization, run_id)
        assert row.state == "pending"
        if at is not None:
            row.available_at = at
        await db.commit()
    return run_id


def selection_only(monkeypatch):
    """Record which kind each claim was without running the attempt body.

    The claim itself is real: real due rows, real ordering, real lease. Only the
    remote work is left out, because these tests ask what was selected.
    """
    picked = []

    async def session(factory, claim):
        picked.append(("session", claim.call_id))
        return True

    async def run(factory, claim):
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


class Stall:
    """Hold every consumer inside one real operation until the test lets go."""

    def __init__(self, count=CONSUMERS):
        self.count = count
        self.gates = []
        self.all_stalled = asyncio.Event()

    async def hold(self):
        gate = asyncio.Event()
        self.gates.append(gate)
        if len(self.gates) >= self.count:
            self.all_stalled.set()
        await gate.wait()

    def release(self, index=0):
        self.gates[index].set()

    def release_all(self):
        for gate in self.gates:
            gate.set()


class Pool:
    """The fixed dispatch consumers, with the kind of every attempt recorded."""

    def __init__(self, factory, monkeypatch, *, count=CONSUMERS):
        self.factory = factory
        self.count = count
        self.selection = []
        self.advanced = asyncio.Event()
        self.tasks = []
        self._stop = asyncio.Event()
        real_session, real_claim = w.process_call_session, w.process_claim

        async def session(factory_, claim):
            self._record(("session", claim.call_id))
            return await real_session(factory_, claim)

        async def run(factory_, claim):
            self._record(
                (
                    "end"
                    if claim.force_finalize or claim.close_without_settlement
                    else "check",
                    claim.identity.run_id,
                )
            )
            return await real_claim(factory_, claim)

        monkeypatch.setattr(w, "process_call_session", session)
        monkeypatch.setattr(w, "process_claim", run)

    def _record(self, key):
        self.selection.append(key)
        self.advanced.set()

    def start(self):
        async def consume():
            while not self._stop.is_set():
                if not await w.run_one_due(self.factory):
                    # Nothing was due at this instant. The real loop waits on its
                    # wake event; here the only thing that matters is that an idle
                    # consumer comes back, so it yields and asks again.
                    await asyncio.sleep(0.002)

        self.tasks = [asyncio.create_task(consume()) for _ in range(self.count)]

    async def until(self, count, *, timeout=10):
        while len(self.selection) < count:
            self.advanced.clear()
            if len(self.selection) >= count:
                return
            await asyncio.wait_for(self.advanced.wait(), timeout)

    async def stop(self):
        self._stop.set()
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)


def session_send(monkeypatch, identity, *, stall=None):
    """A real session POST that never answers until the stall is released."""
    bound = []

    class Response:
        status_code = 201

        def __init__(self, run_id):
            self._run_id = run_id

        def json(self):
            return {"runId": self._run_id}

    class Rest:
        configured = True
        session_path = staticmethod(chat_svc.ChatSvcRest.session_path)

        async def post(self, path, **kwargs):
            if stall is not None:
                await stall.hold()
            run_id = f"run-s{len(bound)}"
            bound.append(run_id)
            return Response(run_id)

    async def resolve(member_id, character_id, run_id):
        return RunIdentity(
            run_id, identity.member_id, identity.character_id, identity.stage_uid,
            identity.affinity_base,
        )

    monkeypatch.setattr(chat_svc, "_rest", lambda: Rest())
    monkeypatch.setattr(chat_svc, "resolve_run_identity", resolve)
    return bound


# ---------------------------------------------------------------------------
# Task 1: which kind gets the next free dispatch slot, per kind of stall.
# ---------------------------------------------------------------------------


async def test_a_stalled_session_send_holds_every_consumer_and_the_freed_slot_takes_the_end(
    db_session_factory, monkeypatch
):
    identity, call_id, request = await seeded(db_session_factory)
    await session_due(db_session_factory, call_id, request)
    await another_call_session_due(db_session_factory, identity, request)
    stall = Stall()
    session_send(monkeypatch, identity, stall=stall)
    pool = Pool(db_session_factory, monkeypatch)
    pool.start()
    try:
        await asyncio.wait_for(stall.all_stalled.wait(), 10)
        assert [kind for kind, _ in pool.selection] == ["session", "session"]

        # The end becomes due while both consumers are inside the remote send.
        await run_due(db_session_factory, identity, "run-end", end=True)
        assert w.dispatch_in_flight.active == CONSUMERS
        assert "end" not in [kind for kind, _ in pool.selection]

        stall.release(0)
        await pool.until(3)
        assert pool.selection[2] == ("end", "run-end")
    finally:
        stall.release_all()
        await pool.stop()


async def test_a_stalled_end_read_holds_every_consumer_and_the_freed_slot_takes_the_session(
    db_session_factory, monkeypatch
):
    identity, call_id, request = await seeded(db_session_factory)
    stall = Stall()

    async def run_body(member_id, run_id, *, timeout=None):
        await stall.hold()
        return None

    monkeypatch.setattr(chat_svc, "_run_body", run_body)
    for index in range(CONSUMERS):
        await run_due(db_session_factory, identity, f"run-end-{index}", end=True)
    pool = Pool(db_session_factory, monkeypatch)
    pool.start()
    try:
        await asyncio.wait_for(stall.all_stalled.wait(), 10)
        assert [kind for kind, _ in pool.selection] == ["end", "end"]

        await session_due(db_session_factory, call_id, request)
        assert w.dispatch_in_flight.active == CONSUMERS
        assert "session" not in [kind for kind, _ in pool.selection]

        stall.release(0)
        await pool.until(3)
        assert pool.selection[2] == ("session", call_id)
    finally:
        stall.release_all()
        await pool.stop()


async def test_a_stalled_bind_commit_holds_a_real_checkout_and_the_freed_slot_takes_the_end(
    db_session_factory, monkeypatch
):
    """The stall here is a database session the consumer is holding open."""
    identity, call_id, request = await seeded(db_session_factory)
    await session_due(db_session_factory, call_id, request)
    await another_call_session_due(db_session_factory, identity, request)
    stall = Stall()
    session_send(monkeypatch, identity)
    real_bind = s.finish_call_session_bind

    async def bind(db, *, claim, identity, now):
        await stall.hold()
        return await real_bind(db, claim=claim, identity=identity, now=now)

    monkeypatch.setattr(s, "finish_call_session_bind", bind)
    pool = Pool(db_session_factory, monkeypatch)
    pool.start()
    try:
        await asyncio.wait_for(stall.all_stalled.wait(), 10)
        await run_due(db_session_factory, identity, "run-end", end=True)
        assert w.dispatch_in_flight.active == CONSUMERS
        assert "end" not in [kind for kind, _ in pool.selection]

        stall.release(0)
        await pool.until(3)
        assert pool.selection[2] == ("end", "run-end")
    finally:
        stall.release_all()
        await pool.stop()


# ---------------------------------------------------------------------------
# Task 1: the binding wait is split by measured time, not by one sample.
# ---------------------------------------------------------------------------


def test_a_binding_wait_with_no_published_stage_belongs_to_dispatch():
    command_stages.reset()
    started_ns = command_stages.time.monotonic_ns()
    command_stages.absorb_session_wait(41, started_ns=started_ns - 20_000_000)
    breakdown = command_stages.binding_breakdown()
    assert set(breakdown) == {"session_due"}
    assert breakdown["session_due"] >= 20.0
    assert command_stages.binding_reason() == "session_due"
    command_stages.reset()


def test_a_binding_wait_is_split_across_the_stages_the_command_published():
    command_stages.reset()
    now_ns = command_stages.time.monotonic_ns()
    started_ns = now_ns - 100_000_000
    stages = command_stages._session_stages(42)
    stages.append(["session_http", started_ns + 10_000_000, started_ns + 70_000_000])
    stages.append(["identity_lookup", started_ns + 70_000_000, started_ns + 80_000_000])
    command_stages.absorb_session_wait(42, started_ns=started_ns)
    breakdown = command_stages.binding_breakdown()
    assert round(breakdown["session_http"]) == 60
    assert round(breakdown["identity_lookup"]) == 10
    # The 10 ms before the claim and everything after the last stage is dispatch.
    assert round(breakdown["session_due"]) >= 30
    assert command_stages.binding_reason() == "session_http"
    command_stages.reset()


def test_a_stage_that_started_before_this_request_only_counts_its_overlap():
    command_stages.reset()
    now_ns = command_stages.time.monotonic_ns()
    stages = command_stages._session_stages(43)
    stages.append(["session_http", now_ns - 90_000_000, now_ns - 30_000_000])
    command_stages.absorb_session_wait(43, started_ns=now_ns - 50_000_000)
    breakdown = command_stages.binding_breakdown()
    assert round(breakdown["session_http"]) == 20
    assert round(breakdown["session_due"]) >= 30
    command_stages.reset()


def test_the_earlier_call_barrier_stays_a_separate_reason_from_this_call_s_bind():
    command_stages.reset()
    command_stages.add_binding_wait("previous_call_barrier", 40_000_000)
    now_ns = command_stages.time.monotonic_ns()
    stages = command_stages._session_stages(44)
    stages.append(["binding_commit", now_ns - 25_000_000, now_ns - 5_000_000])
    command_stages.absorb_session_wait(44, started_ns=now_ns - 30_000_000)
    breakdown = command_stages.binding_breakdown()
    assert round(breakdown["previous_call_barrier"]) == 40
    assert round(breakdown["binding_commit"]) == 20
    assert command_stages.binding_reason() == "previous_call_barrier"
    command_stages.reset()


async def test_a_waiting_request_charges_a_stalled_session_send_to_chat_not_dispatch(
    db_session_factory, monkeypatch
):
    """The waiter and the command run in different tasks; the split is measured.

    The request never observes the send itself. It reads the stages the dispatch
    consumer published for this call and folds the overlap into its own binding
    accounting, so the answer is a duration and not whatever the command happened
    to be doing when the request last woke.

    The send is released only once this request is registered as an observer, so
    the overlap it charges to Chat is strictly positive without any sleep. How the
    same arithmetic ranks the reasons is fixed by the unit tests above, which can
    state exact durations that a live scheduler cannot.
    """
    import app.db.session

    command_stages.reset()
    monkeypatch.setattr(app.db.session, "AsyncSessionLocal", db_session_factory)
    identity, call_id, request = await seeded(db_session_factory)
    await session_due(db_session_factory, call_id, request)
    stall = Stall(count=1)
    session_send(monkeypatch, identity, stall=stall)
    runner = w.FinalizationWorker(db_session_factory, poll_seconds=0.01)
    runner.start()
    # The route binds the request's identity before it waits, which is also what
    # installs the accounting this request's binding wait accumulates into.
    command_stages.bind(request_id="test-request", call_id=call_id)
    try:
        await asyncio.wait_for(stall.all_stalled.wait(), 10)

        async def release_once_the_request_is_waiting():
            while f"call:{call_id}" not in runner.observations:
                await asyncio.sleep(0)
            stall.release(0)

        releasing = asyncio.create_task(release_once_the_request_is_waiting())
        assert await asyncio.wait_for(
            w.wait_for_call_session(
                db_session_factory,
                member_id=identity.member_id,
                character_id=identity.character_id,
                call_id=call_id,
                timeout_seconds=10,
            ),
            10,
        )
        await releasing
    finally:
        stall.release_all()
        await runner.stop()
    breakdown = command_stages.binding_breakdown()
    assert breakdown.get("session_http", 0) > 0
    assert breakdown.get("binding_commit", 0) > 0
    assert "previous_call_barrier" not in breakdown


# ---------------------------------------------------------------------------
# Task 3: the contracts a selection change must not disturb.
# ---------------------------------------------------------------------------


async def test_an_expired_lease_is_redelivered_to_the_next_consumer_once(
    db_session_factory, monkeypatch
):
    """A consumer lost mid-attempt leaves recoverable durable state, not a hole."""
    identity, _, _ = await seeded(db_session_factory)
    await run_due(db_session_factory, identity, "run-end", end=True)
    monkeypatch.setattr(w, "lease_timeout_seconds", lambda settings: 0.05)
    stall = Stall(count=1)

    async def run_body(member_id, run_id, *, timeout=None):
        await stall.hold()
        return None

    monkeypatch.setattr(chat_svc, "_run_body", run_body)
    attempt = asyncio.create_task(w.run_one_due(db_session_factory))
    await asyncio.wait_for(stall.all_stalled.wait(), 10)
    attempt.cancel()
    with pytest.raises(asyncio.CancelledError):
        await attempt
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, "run-end")
        assert row.state == "running" and row.attempt_count == 1
        # Still leased, so the command is not redelivered while its owner may
        # live. The claim itself is asked, not a candidate read, because the
        # lease is what has to hold.
        assert await f.claim_due(db, now=w.now(), lease_seconds=90) is None
        row.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        await db.commit()
    picked = selection_only(monkeypatch)
    assert await w.run_one_due(db_session_factory)
    assert picked == [("end", "run-end")]
    async with db_session_factory() as db:
        assert (await db.get(ChatRunFinalization, "run-end")).attempt_count == 2


async def test_a_request_arriving_while_a_check_runs_replays_it_as_a_due_end(
    db_session_factory, monkeypatch
):
    """Ready replay: a version bumped mid-attempt makes the command due again."""
    identity, _, _ = await seeded(db_session_factory)
    await run_due(db_session_factory, identity, "run-A", end=False)
    claimed = asyncio.Event()
    release = asyncio.Event()

    async def run(factory, claim):
        claimed.set()
        await release.wait()
        async with db_session_factory() as db:
            outcome = await f.finish_check(db, claim=claim, now=w.now())
            await db.commit()
            return outcome

    monkeypatch.setattr(w, "process_claim", run)
    attempt = asyncio.create_task(w.run_one_due(db_session_factory))
    await asyncio.wait_for(claimed.wait(), 10)
    async with db_session_factory() as db:
        await f.request_run(db, run_id="run-A", force=True)
        await db.commit()
    release.set()
    assert await asyncio.wait_for(attempt, 10)
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, "run-A")
        assert row.state == "pending" and row.force_finalize
        replayed = await f.claim_due(db, now=w.now(), lease_seconds=90)
        assert replayed is not None and replayed.force_finalize
