"""Which kind of command a freed dispatch slot takes, and what a request waited on.

Two questions live here. The first is measurement: when a request sits in binding
wait, the reason has to name an owner, so the wait is split by measured time into
the barrier of an earlier call, the API's own dispatch delay, the two remote waits
on Chat and the bind transaction. The second is policy: session creation, end and
check share one fixed consumer set, and end and check additionally share one
durable table ordered only by due time, so a due end could sit behind an arbitrary
backlog of older checks.

Nothing here sleeps to make an assertion true. A consumer that must not claim is
one that is blocked inside a gated attempt, and a claim that must happen is
awaited on the event the claim itself sets.
"""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models import MemberCharacter, VideoChatting
from app.models.chatting.call_finalization_intent import CallFinalizationIntent
from app.models.chatting.chat_run_finalization import ChatRunFinalization
from app.services.character import chat_svc
from app.services.common import command_stages
from app.services.conversation import call_session as s
from app.services.conversation import finalization as f
from app.services.conversation import finalization_worker as w
from app.services.conversation.finalization_types import AttemptOutcome, RunIdentity
from tests.services.test_call_session import unbound
from tests.chat_clients import current_chat, install_chat, same_chat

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

        async def session(chat, factory_, claim):
            self._record(("session", claim.call_id))
            return await real_session(chat, factory_, claim)

        async def run(chat, factory_, claim):
            self._record(
                (
                    "end"
                    if claim.force_finalize or claim.close_without_settlement
                    else "check",
                    claim.identity.run_id,
                )
            )
            return await real_claim(chat, factory_, claim)

        monkeypatch.setattr(w, "process_call_session", session)
        monkeypatch.setattr(w, "process_claim", run)

    def _record(self, key):
        self.selection.append(key)
        self.advanced.set()

    def start(self):
        async def consume():
            while not self._stop.is_set():
                if not await w.run_one_due(current_chat(), self.factory):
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

    async def resolve(chat, member_id, character_id, run_id):
        return RunIdentity(
            run_id, identity.member_id, identity.character_id, identity.stage_uid,
        )

    install_chat(monkeypatch, same_chat(Rest()))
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

    async def run_body(chat, member_id, run_id, *, rest=None):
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
# Task 2: the proven blocking, and the limits the fix must not cross.
# ---------------------------------------------------------------------------


async def test_a_due_end_is_not_queued_behind_a_backlog_of_older_checks(
    db_session_factory, monkeypatch
):
    """End and check share one table ordered by due time, so age alone starves end.

    Before the kind rotation the first three claims were three checks and the end
    waited for the whole backlog to drain. The backlog here is small enough to
    write down; nothing bounds it in production.
    """
    identity, _, _ = await seeded(db_session_factory)
    base = datetime.now(timezone.utc) - timedelta(minutes=5)
    for index in range(6):
        await run_due(
            db_session_factory, identity, f"check-{index}", end=False,
            at=base + timedelta(seconds=index),
        )
    await run_due(
        db_session_factory, identity, "run-end", end=True, at=base + timedelta(minutes=1)
    )
    picked = selection_only(monkeypatch)
    for _ in range(3):
        assert await w.run_one_due(current_chat(), db_session_factory)
    kinds = [kind for kind, _ in picked]
    assert kinds.count("end") == 1
    assert kinds.index("end") == 0
    assert [name for kind, name in picked if kind == "check"] == ["check-0", "check-1"]


async def test_one_waiting_kind_keeps_every_dispatch_slot(
    db_session_factory, monkeypatch
):
    """Alternating must not idle a slot while the other kind has nothing due."""
    identity, _, _ = await seeded(db_session_factory)
    for index in range(4):
        await run_due(db_session_factory, identity, f"check-{index}", end=False)
    picked = selection_only(monkeypatch)
    for _ in range(4):
        assert await w.run_one_due(current_chat(), db_session_factory)
    assert [kind for kind, _ in picked] == ["check"] * 4
    assert not await w.run_one_due(current_chat(), db_session_factory)


async def test_three_waiting_kinds_take_turns_instead_of_one_taking_every_slot(
    db_session_factory, monkeypatch
):
    identity, call_id, request = await seeded(db_session_factory)
    await session_due(db_session_factory, call_id, request)
    await another_call_session_due(db_session_factory, identity, request)
    for index in range(2):
        await run_due(db_session_factory, identity, f"check-{index}", end=False)
        await run_due(db_session_factory, identity, f"end-{index}", end=True)
    picked = selection_only(monkeypatch)
    for _ in range(6):
        assert await w.run_one_due(current_chat(), db_session_factory)
    kinds = [kind for kind, _ in picked]
    assert sorted(kinds) == ["check", "check", "end", "end", "session", "session"]
    # No kind takes two slots in a row while the others are still waiting.
    assert kinds[:3] == kinds[3:]


async def test_a_run_targeted_call_still_takes_that_run_and_never_a_session(
    db_session_factory, monkeypatch
):
    identity, call_id, request = await seeded(db_session_factory)
    await session_due(db_session_factory, call_id, request)
    await run_due(db_session_factory, identity, "run-end", end=True)
    picked = selection_only(monkeypatch)
    assert await w.run_one_due(current_chat(), db_session_factory, run_id="run-end")
    assert picked == [("end", "run-end")]
    assert not await w.run_one_due(current_chat(), db_session_factory, run_id="run-missing")
    assert picked == [("end", "run-end")]


async def test_prefer_session_takes_a_due_session_out_of_rotation_order(
    db_session_factory, monkeypatch
):
    """The preserved bias still overrides whose turn it is, and only then.

    The rotation is left pointing past session in both halves, so the only thing
    that differs between them is the argument.
    """
    identity, call_id, request = await seeded(db_session_factory)
    await session_due(db_session_factory, call_id, request)
    await another_call_session_due(db_session_factory, identity, request)
    for index in range(2):
        await run_due(db_session_factory, identity, f"end-{index}", end=True)
    picked = selection_only(monkeypatch)

    w.dispatch_rotation.assign("session")
    assert await w.run_one_due(current_chat(), db_session_factory)
    assert picked[0][0] == "end"

    w.dispatch_rotation.assign("session")
    assert await w.run_one_due(current_chat(), db_session_factory, prefer_session=True)
    assert picked[1][0] == "session"
async def test_the_candidate_read_never_reports_work_the_claims_cannot_take(
    db_session_factory,
):
    """A read that drifts from the claim would send a slot to an empty kind.

    Retry backoff, the lease fence and the end barrier all live in the claim's
    condition, so the read has to be the same condition or the policy is deciding
    on rows that do not exist.
    """
    identity, call_id, request = await seeded(db_session_factory)
    await session_due(db_session_factory, call_id, request)
    await run_due(db_session_factory, identity, "run-end", end=True)
    await run_due(db_session_factory, identity, "run-check", end=False)
    later = datetime.now(timezone.utc) + timedelta(days=1)
    async with db_session_factory() as db:
        # Retry backoff on every kind: nothing is due, and the read must say so.
        for run_id in ("run-end", "run-check"):
            (await db.get(ChatRunFinalization, run_id)).available_at = later
        (await db.get(CallFinalizationIntent, call_id)).session_available_at = later
        await db.commit()
    async with db_session_factory() as db:
        assert await w._due_kinds(db, now=await f.database_now(db, w.now())) == frozenset()
    assert not await w.run_one_due(current_chat(), db_session_factory)

    async with db_session_factory() as db:
        now = await f.database_now(db, w.now())
        for run_id in ("run-end", "run-check"):
            (await db.get(ChatRunFinalization, run_id)).available_at = now
        (await db.get(CallFinalizationIntent, call_id)).session_available_at = now
        await db.commit()
    async with db_session_factory() as db:
        assert await w._due_kinds(db, now=await f.database_now(db, w.now())) == frozenset(
            {"session", "end", "check"}
        )


async def test_a_command_already_dispatched_to_chat_is_not_a_dispatch_candidate(
    db_session_factory,
):
    """A long assessment wait is Chat's durable state, not a held execution slot."""
    identity, _, _ = await seeded(db_session_factory)
    await run_due(db_session_factory, identity, "run-end", end=True)
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, "run-end")
        row.lifecycle_dispatched_at = datetime.now(timezone.utc)
        await db.commit()
    async with db_session_factory() as db:
        assert await w._due_kinds(db, now=await f.database_now(db, w.now())) == frozenset()
    assert not await w.run_one_due(current_chat(), db_session_factory)


async def test_the_candidate_read_takes_no_lease_and_leaves_the_row_claimable(
    db_session_factory, monkeypatch
):
    identity, _, _ = await seeded(db_session_factory)
    await run_due(db_session_factory, identity, "run-end", end=True)
    async with db_session_factory() as db:
        assert "end" in await w._due_kinds(db, now=await f.database_now(db, w.now()))
        await db.commit()
    async with db_session_factory() as db:
        row = await db.get(ChatRunFinalization, "run-end")
        assert row.state == "pending" and row.lease_token is None
    picked = selection_only(monkeypatch)
    assert await w.run_one_due(current_chat(), db_session_factory)
    assert picked == [("end", "run-end")]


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
    runner = w.FinalizationWorker(db_session_factory, current_chat(), poll_seconds=0.01)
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
    monkeypatch.setattr(w, "lease_timeout_seconds", lambda settings: 90.0)
    stall = Stall(count=1)

    async def run_body(chat, member_id, run_id, *, rest=None):
        await stall.hold()
        return None

    monkeypatch.setattr(chat_svc, "_run_body", run_body)
    attempt = asyncio.create_task(w.run_one_due(current_chat(), db_session_factory))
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
    assert await w.run_one_due(current_chat(), db_session_factory)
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

    async def run(chat, factory, claim):
        claimed.set()
        await release.wait()
        async with db_session_factory() as db:
            outcome = await f.finish_check(db, claim=claim, now=w.now())
            await db.commit()
            return outcome

    monkeypatch.setattr(w, "process_claim", run)
    attempt = asyncio.create_task(w.run_one_due(current_chat(), db_session_factory))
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
