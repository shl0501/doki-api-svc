"""R00 command-stage evidence: the sink's contract and dispatch selection order.

Execution order is fixed with `asyncio.Event`, so nothing here depends on how
fast the host happens to be. No load is generated and no database is used.
"""

import asyncio
import json
import os
from collections import deque
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import pytest
from tests.chat_clients import make_chat


def diag():
    from app.services.common import command_stages

    return command_stages


@pytest.fixture(autouse=True)
def clean_sink():
    diag().reset()
    yield
    diag().reset()


def test_every_span_opens_and_closes_so_a_lost_span_stays_missing():
    d = diag()
    d.bind(call_id=7)
    with d.phase("intent_commit", command_kind="end"):
        pass
    with pytest.raises(asyncio.CancelledError):
        with d.phase("observer_wait", command_kind="end"):
            raise asyncio.CancelledError
    rows = d.drain()
    events = [row["event"] for row in rows]
    assert events == [
        "command_stage_open", "command_stage", "command_stage_open", "command_stage",
    ]
    assert rows[3]["outcome"] == "cancelled"
    assert all(row["call_id"] == 7 for row in rows)


def test_unknown_identity_stays_null_and_is_never_invented():
    d = diag()
    d.bind(run_id="run-1")
    with d.phase("dispatch_queue"):
        pass
    row = d.drain()[1]
    assert row["run_id"] == "run-1"
    assert row["request_id"] is None and row["call_id"] is None
    assert row["operation_id"] is None and row["attempt"] is None


def test_identity_learned_mid_span_is_published_beside_the_pairing_key():
    """Open and close must still pair, so what a span learned is kept separate."""
    d = diag()
    d.bind(call_id=7)
    with d.phase("dispatch_claim"):
        d.rebind(run_id="run-9", attempt=3)
    opened, closed = d.drain()
    assert closed["run_id"] is None and closed["call_id"] == opened["call_id"]
    assert closed["learned"] == {"run_id": "run-9", "attempt": 3}
    # An attempt that was unknown at open is adopted, so a reclaimed lease closes
    # against the attempt it actually ran with.
    assert closed["attempt"] == 3


def test_dispatch_claim_publishes_the_shape_the_reducer_pairs_on():
    """The claim span opens before the claim exists, so its attempt arrives late.

    The reducer pairs open and close on the identity the span opened with and
    adopts an attempt that was null at open. This asserts the exact record shape
    that rule depends on, from the same call order `run_one_due` uses.
    """
    d = diag()
    d.bind()
    with d.phase("dispatch_queue"):
        with d.nested("runner_wait", reason="lifecycle_execution"):
            pass
    with d.phase("dispatch_claim"):
        d.rebind(run_id="run-77", operation_id="op-77", attempt=2)
    rows = d.drain()
    opened = next(r for r in rows if r["event"] == "command_stage_open"
                  and r["phase"] == "dispatch_claim")
    closed = next(r for r in rows if r["event"] == "command_stage"
                  and r["phase"] == "dispatch_claim")
    assert opened["attempt"] is None and closed["attempt"] == 2
    assert all(opened[key] == closed[key] for key in ("run_id", "call_id", "request_id"))
    assert opened["started_ns"] == closed["started_ns"]
    assert closed["learned"] == {"run_id": "run-77", "operation_id": "op-77", "attempt": 2}


def test_a_retry_reports_its_deadline_against_the_first_request_that_arrived():
    """Attempt budgets are observed, and compared to the originating deadline.

    Nothing here changes a budget: `budget_seconds` is still whatever the attempt
    received. What is added is the arrival this process recorded for the same
    call, so the record can say that the attempt's deadline runs past the first
    request's absolute deadline instead of leaving that unknowable.
    """
    d = diag()
    d.bind(request_id="req-1", call_id=7)
    d.note_first_request()
    first = d.first_request_ns()
    assert first is not None

    # A later attempt claims the same call and knows only its own start.
    d.bind(call_id=7, attempt=3)
    d.deadline(
        command_kind="end",
        absolute_deadline_ns=first + 90 * 1_000_000_000,
        budget_seconds=60.0,
        budget_scope="attempt",
        request_budget_seconds=45.0,
    )
    row = [r for r in d.drain() if r["event"] == "command_stage_deadline"][-1]
    assert row["first_request_ns"] == first
    assert row["request_deadline_ns"] == first + 45 * 1_000_000_000
    assert row["exceeds_request_deadline"] is True
    assert row["budget_scope"] == "attempt" and row["budget_seconds"] == 60.0


def test_a_deadline_outside_this_process_stays_unknown_not_reconstructed():
    d = diag()
    d.bind(call_id=99, attempt=1)
    d.deadline(
        command_kind="end",
        absolute_deadline_ns=1,
        budget_seconds=60.0,
        request_budget_seconds=45.0,
    )
    row = [r for r in d.drain() if r["event"] == "command_stage_deadline"][-1]
    assert row["first_request_ns"] is None
    assert row["request_deadline_ns"] is None
    assert row["exceeds_request_deadline"] is None


def test_the_binding_reason_is_the_measured_dominant_one_not_the_first_seen():
    """R03 replaced first-reason-wins with measured time per reason.

    A wait that moves through several stages has no single true label, so the
    reasons accumulate and the longest one names the segment.
    """
    d = diag()
    assert d.binding_reason() == "run_open"
    d.add_binding_wait("previous_call_barrier", 3_000_000)
    d.add_binding_wait("session_http", 9_000_000)
    d.add_binding_wait("previous_call_barrier", 1_000_000)
    assert d.binding_reason() == "session_http"
    assert d.binding_breakdown() == {
        "previous_call_barrier": 4.0, "session_http": 9.0,
    }
    with pytest.raises(ValueError):
        d.add_binding_wait("private-reason", 1)


def test_an_expired_lease_retry_is_a_separate_attempt():
    d = diag()
    for attempt in (1, 2):
        d.bind(run_id="run-1", attempt=attempt)
        with d.phase("http_send", command_kind="end"):
            pass
    attempts = [row["attempt"] for row in d.drain() if row["event"] == "command_stage"]
    assert attempts == [1, 2]


def test_a_link_record_joins_an_identity_learned_later():
    d = diag()
    d.bind(call_id=7)
    d.link(run_id="run-9", attempt=1)
    row = d.drain()[0]
    assert row["event"] == "command_stage_link"
    assert row["call_id"] == 7 and row["run_id"] is None
    assert row["learned"] == {
        "request_id": None, "call_id": None, "run_id": "run-9",
        "operation_id": None, "attempt": 1,
    }


def test_unknown_labels_are_rejected_and_never_reach_the_ring():
    d = diag()
    with pytest.raises(ValueError):
        with d.phase("private-run-id"):
            pass
    with pytest.raises(ValueError):
        with d.nested("private-span", parent_phase="http_send"):
            pass
    with pytest.raises(ValueError):
        d.bind(member_id=1)
    with pytest.raises(ValueError):
        d.readiness(due_at_source="wall_clock")
    with pytest.raises(ValueError):
        d.rejection(segment="private", reason=None)
    assert "private" not in json.dumps(d.snapshot())


def test_a_nested_span_names_the_phase_that_opened_it():
    d = diag()
    d.bind(run_id="run-1")
    with d.phase("dispatch_claim"):
        with d.nested("db_pool_wait"):
            pass
    rows = [row for row in d.drain() if row["event"] == "command_stage_nested"]
    assert rows[0]["span"] == "db_pool_wait"
    assert rows[0]["parent_phase"] == "dispatch_claim"


def test_a_session_opened_outside_any_command_is_unattributed_not_misattributed():
    d = diag()
    with d.nested("db_checkout"):
        pass
    row = [r for r in d.drain() if r["event"] == "command_stage_nested"][0]
    assert row["parent_phase"] is None


async def test_pool_wait_and_checkout_are_separate_and_survive_the_semaphore():
    """db_pool_wait ends when a connection is in hand, not when a permit is granted.

    The permit moment is recorded beside it as evidence, so removing the
    foreground semaphore in R01 changes what db_pool_wait contains but not what
    it means.
    """
    d = diag()
    d.bind(run_id="run-1")
    async with d.db_session(role="background") as span:
        d.mark_permit()
        span["acquired_ns"] = span["permit_ns"] + 1
        span["released_ns"] = span["acquired_ns"] + 5
    rows = {row["span"]: row for row in d.drain() if row["event"] == "command_stage_nested"}
    assert set(rows) == {"db_pool_wait", "db_checkout"}
    assert rows["db_pool_wait"]["ended_ns"] == span["acquired_ns"]
    assert rows["db_pool_wait"]["permit_ns"] == span["permit_ns"]
    assert rows["db_checkout"]["started_ns"] == span["acquired_ns"]
    assert rows["db_checkout"]["ended_ns"] == span["released_ns"]
    assert rows["db_pool_wait"]["reason"] == "background"


async def test_a_session_that_never_got_a_connection_has_no_checkout_sample():
    d = diag()
    async with d.db_session(role="foreground"):
        pass
    rows = [row for row in d.drain() if row["event"].startswith("command_stage_nested")]
    assert [row["event"] for row in rows] == ["command_stage_nested_open"]
    assert rows[0]["span"] == "db_pool_wait"


def test_a_refusal_is_counted_rather_than_recorded_as_a_zero_length_span():
    d = diag()
    d.rejection(segment="preparation", reason="request_owner_capacity_full")
    row = d.drain()[0]
    assert row["event"] == "command_stage_rejection"
    assert "started_ns" not in row and "ended_ns" not in row


def test_a_full_ring_counts_drops_instead_of_lowering_a_percentile(monkeypatch):
    d = diag()
    monkeypatch.setattr(d, "_CAPACITY", 4)
    monkeypatch.setattr(d, "_records", type(d._records)(maxlen=4))
    d.bind(run_id="run-1")
    for _ in range(3):
        with d.phase("http_send"):
            pass
    assert d.dropped() == 2
    assert d.snapshot()["buffered"] == 4


def test_the_stream_capacity_lease_publishes_its_owner_segments():
    from app.services.chat_stream.capacity import StreamCapacity

    d = diag()

    async def scenario():
        capacity = StreamCapacity(2)
        lease = await capacity.acquire_request()
        await lease.enter_binding_wait()
        stream = await lease.promote_to_stream()
        with stream.upstream_segment():
            pass
        await stream.aclose()
        rejected = await capacity.acquire_request()
        await rejected.aclose()

    asyncio.run(scenario())
    segments = [
        row["segment"]
        for row in d.drain()
        if row["event"] == "command_stage_nested" and row["span"] == "request_owner"
    ]
    assert set(segments) == {"preparation", "binding", "upstream", "stream", "cleanup"}


def test_owner_segments_carry_the_request_identity_that_produced_them():
    """Without a bound identity the five segments cannot be joined to anything."""
    from app.services.chat_stream.capacity import StreamCapacity

    d = diag()

    async def scenario():
        d.bind(request_id="req-9", call_id=41)
        capacity = StreamCapacity(2)
        lease = await capacity.acquire_request()
        await lease.enter_binding_wait()
        d.rebind(run_id="run-9")
        stream = await lease.promote_to_stream()
        with stream.upstream_segment():
            pass
        await stream.aclose()

    asyncio.run(scenario())
    owners = [
        row for row in d.drain()
        if row["event"] == "command_stage_nested" and row["span"] == "request_owner"
    ]
    assert owners
    for row in owners:
        assert (row["request_id"], row["call_id"], row["run_id"]) == ("req-9", 41, "run-9")


def test_the_binding_segment_names_why_the_owner_waited():
    from app.services.chat_stream.capacity import StreamCapacity

    d = diag()

    async def scenario():
        capacity = StreamCapacity(2)
        lease = await capacity.acquire_request()
        await lease.enter_binding_wait()
        # The worker measures this while it waits on an earlier call's barrier.
        d.add_binding_wait("previous_call_barrier", 5_000_000)
        stream = await lease.promote_to_stream()
        await stream.aclose()

    asyncio.run(scenario())
    binding = next(
        row for row in d.drain()
        if row.get("segment") == "binding" and row["event"] == "command_stage_nested"
    )
    assert binding["reason"] == "previous_call_barrier"
    assert binding["reason_ms"] == {"previous_call_barrier": 5.0}


def test_the_five_segments_partition_the_owner_lifetime_without_overlapping():
    """upstream ran inside stream before; stream now starts where upstream ends."""
    from app.services.chat_stream.capacity import StreamCapacity

    d = diag()

    async def scenario():
        capacity = StreamCapacity(2)
        lease = await capacity.acquire_request()
        await lease.enter_binding_wait()
        stream = await lease.promote_to_stream()
        with stream.upstream_segment():
            pass
        await stream.aclose()

    asyncio.run(scenario())
    spans = {
        row["segment"]: (row["started_ns"], row["ended_ns"])
        for row in d.drain()
        if row["event"] == "command_stage_nested" and row["span"] == "request_owner"
    }
    order = ["preparation", "binding", "upstream", "stream", "cleanup"]
    for earlier, later in zip(order, order[1:]):
        assert spans[earlier][1] <= spans[later][0], f"{earlier} overlaps {later}"


def test_an_owner_released_before_promotion_is_not_recorded_as_a_clean_run():
    from app.services.chat_stream.capacity import StreamCapacity

    d = diag()

    async def scenario():
        capacity = StreamCapacity(2)
        lease = await capacity.acquire_request()
        await lease.enter_binding_wait()
        await lease.aclose()

    asyncio.run(scenario())
    owners = {
        row["segment"]: row for row in d.drain()
        if row["event"] == "command_stage_nested" and row["span"] == "request_owner"
    }
    assert owners["preparation"]["outcome"] == "cancelled"
    assert owners["binding"]["outcome"] == "cancelled"
    assert owners["preparation"]["reason"] == "binding_owner_released"


def test_an_unfamiliar_capacity_phase_is_not_relabelled_as_preparation():
    from app.services.chat_stream.capacity import StreamCapacity

    d = diag()
    capacity = StreamCapacity(1)
    capacity._record("relay", 0.0, "rejected", "relay_budget_full")
    row = next(r for r in d.drain() if r["event"] == "command_stage_rejection")
    assert row["segment"] == "unknown"
    assert row["reason"] == "relay_budget_full"


def test_request_owner_refusals_are_counted_per_segment():
    from app.services.chat_stream.capacity import (
        ChatStreamCapacityExceeded,
        StreamCapacity,
    )

    d = diag()

    async def scenario():
        capacity = StreamCapacity(1)
        held = await capacity.acquire_request()
        with pytest.raises(ChatStreamCapacityExceeded):
            await capacity.acquire_request()
        await held.aclose()

    asyncio.run(scenario())
    refusals = [row for row in d.drain() if row["event"] == "command_stage_rejection"]
    assert len(refusals) == 1
    assert refusals[0]["segment"] == "preparation"
    assert refusals[0]["reason"] == "request_owner_capacity_full"


CONSUMERS = 4
# Enough scheduler passes for every consumer task to reach its next await. No
# clock advances here, so this bounds iterations rather than elapsed time.
_SETTLE_PASSES = 20


def _session_claim(call_id):
    from app.services.conversation.call_session import CallSessionClaim
    from datetime import datetime, timezone

    return CallSessionClaim(
        call_id=call_id,
        idempotency_key=uuid4().hex,
        request={},
        lease_token=uuid4(),
        lease_until=datetime.now(timezone.utc),
        attempt_count=1,
        failure_count=0,
    )


def _end_claim(run_id):
    from app.services.conversation.finalization_types import FinalizationClaim, RunIdentity

    return FinalizationClaim(
        identity=RunIdentity(run_id, 1, 2, uuid4()),
        lease_token=uuid4(),
        claimed_version=1,
        force_finalize=True,
        requested_turn_no=None,
        attempt_count=1,
        close_without_settlement=False,
    )


class _Harness:
    """Real `run_one_due` consumers over controlled due sets, with no database."""

    def __init__(self, monkeypatch):
        from app.services.common.capacity import BoundedBudget
        from app.services.conversation import call_session
        from app.services.conversation import finalization as f
        from app.services.conversation import finalization_worker as worker

        self.worker = worker
        self.sessions = deque()
        self.ends = deque()
        self.selection = []
        self.gates = {}
        self.entered = asyncio.Event()
        self.busy = 0

        class Session:
            async def get(self, *args, **kwargs):
                return None

            async def commit(self):
                return None

            def get_bind(self):
                # The selection asks the store what is due before it claims. This
                # harness answers that with its deques, so the bind only has to
                # name a dialect that needs no explicit write transaction.
                return SimpleNamespace(dialect=SimpleNamespace(name="memory"))

        @asynccontextmanager
        async def session(factory, *, role=None):
            yield Session()

        monkeypatch.setattr(worker, "_session", session)
        monkeypatch.setattr(worker, "_worker_for", lambda _: None)

        async def due_kinds(db, *, now):
            return frozenset(
                kind
                for kind, pending in (("session", self.sessions), ("end", self.ends))
                if pending
            )

        monkeypatch.setattr(worker, "_due_kinds", due_kinds)
        worker.dispatch_rotation.reset()

        async def claim_session(db, *, now, lease_seconds):
            return self.sessions.popleft() if self.sessions else None

        async def claim_run(db, *, now, lease_seconds, run_id=None, kind=None):
            return self.ends.popleft() if self.ends else None

        monkeypatch.setattr(call_session, "claim_due_call_session", claim_session)
        monkeypatch.setattr(f, "claim_due", claim_run)
        monkeypatch.setattr(worker, "process_call_session", self._run_session)
        monkeypatch.setattr(worker, "process_claim", self._run_end)

    async def _hold(self, key):
        self.selection.append(key)
        self.busy += 1
        if self.busy == CONSUMERS:
            self.entered.set()
        gate = self.gates.setdefault(key, asyncio.Event())
        await gate.wait()
        self.busy -= 1

    async def _run_session(self, chat, factory, claim):
        await self._hold(("session", claim.call_id))
        return True

    async def _run_end(self, chat, factory, claim):
        from app.services.conversation.finalization_types import AttemptOutcome

        await self._hold(("end", claim.identity.run_id))
        return AttemptOutcome.SUCCEEDED

    def open(self, key):
        self.gates.setdefault(key, asyncio.Event()).set()

    async def consumers(self):
        async def consume():
            while True:
                # The same call the real fixed consumer loop makes: no preference
                # of its own, because the rotation is shared by all of them now.
                if not await self.worker.run_one_due(make_chat(), None):
                    return

        return [asyncio.create_task(consume()) for _ in range(CONSUMERS)]


async def _settle():
    """Let every runnable task reach its next await without advancing a clock."""
    for _ in range(_SETTLE_PASSES):
        await asyncio.sleep(0)


async def test_busy_session_sends_delay_a_due_end_until_one_slot_returns(monkeypatch):
    """All four consumers inside a slow session send leave a due end unclaimed.

    This is the structural fact stage R03 acts on: session creation and end both
    draw from the same fixed set of dispatch consumers, so a due end waits behind
    the slow sends rather than behind any budget or lock of its own.
    """
    harness = _Harness(monkeypatch)
    harness.sessions.extend(_session_claim(index) for index in range(CONSUMERS))
    tasks = await harness.consumers()
    await harness.entered.wait()
    assert harness.selection == [("session", index) for index in range(CONSUMERS)]

    # The end becomes due while every consumer is still inside its send.
    harness.ends.append(_end_claim("run-end"))
    await _settle()
    assert ("end", "run-end") not in harness.selection

    harness.open(("session", 0))
    await _settle()
    assert harness.selection[CONSUMERS] == ("end", "run-end")

    for key in list(harness.gates):
        harness.open(key)
    harness.open(("end", "run-end"))
    await asyncio.wait_for(asyncio.gather(*tasks), 10)
    assert harness.selection == [
        *[("session", index) for index in range(CONSUMERS)],
        ("end", "run-end"),
    ]


async def test_busy_ends_delay_a_due_session_until_one_slot_returns(monkeypatch):
    """The reverse case: a due session waits behind four in-flight end attempts."""
    harness = _Harness(monkeypatch)
    harness.ends.extend(_end_claim(f"run-{index}") for index in range(CONSUMERS))
    tasks = await harness.consumers()
    await harness.entered.wait()
    assert harness.selection == [("end", f"run-{index}") for index in range(CONSUMERS)]

    harness.sessions.append(_session_claim(99))
    await _settle()
    assert ("session", 99) not in harness.selection

    harness.open(("end", "run-0"))
    await _settle()
    assert harness.selection[CONSUMERS] == ("session", 99)

    for key in list(harness.gates):
        harness.open(key)
    harness.open(("session", 99))
    await asyncio.wait_for(asyncio.gather(*tasks), 10)


async def test_a_returned_slot_is_assigned_by_the_shared_kind_rotation(
    monkeypatch,
):
    """R00 recorded the old answer here: each consumer's own alternating flag.

    R03 replaced that flag with one rotation shared by the fixed consumers, so a
    returned slot goes to a kind that did not get the last one rather than to
    wherever the freed consumer happened to be. Due age still does not decide it;
    the difference is that the answer is now a policy instead of per-task state.
    The end/check half of that policy, which this fake store cannot express, is
    in tests/test_command_dispatch_fairness.py.
    """
    harness = _Harness(monkeypatch)
    harness.ends.extend(_end_claim(f"run-{index}") for index in range(CONSUMERS))
    tasks = await harness.consumers()
    await harness.entered.wait()

    # Both kinds are due before any slot is returned.
    harness.sessions.append(_session_claim(99))
    harness.ends.append(_end_claim("run-late"))
    await _settle()
    assert harness.selection == [("end", f"run-{index}") for index in range(CONSUMERS)]

    harness.open(("end", "run-0"))
    await _settle()
    # The last four assignments were all ends, so the session takes this slot.
    assert harness.selection[CONSUMERS] == ("session", 99)

    harness.open(("end", "run-1"))
    await _settle()
    assert harness.selection[CONSUMERS + 1] == ("end", "run-late")

    for key in list(harness.gates):
        harness.open(key)
    await _settle()
    for key in list(harness.gates):
        harness.open(key)
    await asyncio.wait_for(asyncio.gather(*tasks), 10)


def test_arrival_is_captured_once_and_carried_to_identities_learned_later():
    """call-only -> call-and-run -> run-only must report one arrival, the first.

    `end_call` binds the call id and records arrival before the intent commit.
    The run id is only readable after that commit, so a second call republishes
    the arrival under it. Finalization dispatch then looks the request up by run
    id alone. If the second call re-read the clock, that lookup would return the
    post-commit instant and the deadline would omit acceptance, lock and commit
    delay.
    """
    d = diag()
    clock = iter([100, 200, 300, 400])
    with mock.patch.object(d.time, "monotonic_ns", lambda: next(clock)):
        # The request arrives knowing only its call id.
        d.bind(request_id="req-1", call_id=7)
        d.note_first_request()
        arrival = d.first_request_ns()
        assert arrival == 100

        # The intent commit returns the run id; the same request notes it again.
        d.rebind(run_id="run-7")
        d.note_first_request()
        assert d.first_request_ns() == 100

        # Dispatch, in another task, knows only the run id.
        d.bind(run_id="run-7", attempt=1)
        assert d.first_request_ns() == 100


def test_a_later_request_does_not_move_an_arrival_that_is_already_recorded():
    d = diag()
    clock = iter([100, 500])
    with mock.patch.object(d.time, "monotonic_ns", lambda: next(clock)):
        d.bind(call_id=11)
        d.note_first_request()
        d.bind(call_id=11)
        d.note_first_request()
        assert d.first_request_ns() == 100


def test_an_identity_with_no_arrival_yet_still_reads_the_clock_once():
    """A run first seen by a worker records its own arrival, not a borrowed one."""
    d = diag()
    clock = iter([700, 900])
    with mock.patch.object(d.time, "monotonic_ns", lambda: next(clock)):
        d.bind(run_id="run-orphan")
        d.note_first_request()
        assert d.first_request_ns() == 700
        d.bind(call_id=42)
        d.note_first_request()
        assert d.first_request_ns() == 900


async def test_periodic_collection_empties_the_ring_before_shutdown(tmp_path, monkeypatch):
    """A destination alone is not collection: something has to keep emptying it.

    The ring holds 20,000 records and a run produces far more than that, so a
    sink that only writes at shutdown loses the beginning of the run while the
    file it leaves behind still looks clean.
    """
    d = diag()
    path = tmp_path / "command-stages.jsonl"
    monkeypatch.setenv("COMMAND_STAGE_LOG", str(path))
    d.bind(call_id=5)
    with d.phase("intent_commit", command_kind="end"):
        pass

    assert d.start_collection(interval_seconds=0) is True
    try:
        async with asyncio.timeout(5):
            while not path.exists():
                await asyncio.sleep(0)
        async with asyncio.timeout(5):
            while not any(
                row.get("event") == "command_stage_drain"
                for row in _written(path)
            ):
                await asyncio.sleep(0)
    finally:
        await d.stop_collection()

    rows = _written(path)
    assert [row["phase"] for row in rows if row["event"] == "command_stage"] == ["intent_commit"]
    markers = [row for row in rows if row["event"] == "command_stage_drain"]
    # Nothing is final while the process is still running.
    assert markers and all(row["final"] is False for row in markers)
    assert all(row["pid"] == os.getpid() for row in markers)

    d.drain_on_shutdown()
    final = [row for row in _written(path) if row["event"] == "command_stage_drain"][-1]
    assert final["final"] is True and final["sequence"] == len(markers) + 1


async def test_a_started_collector_is_not_started_twice(tmp_path, monkeypatch):
    d = diag()
    monkeypatch.setenv("COMMAND_STAGE_LOG", str(tmp_path / "c.jsonl"))
    assert d.start_collection(interval_seconds=0) is True
    try:
        assert d.start_collection(interval_seconds=0) is False
    finally:
        await d.stop_collection()


def test_collection_without_a_destination_does_nothing(monkeypatch):
    d = diag()
    monkeypatch.delenv("COMMAND_STAGE_LOG", raising=False)
    assert d.start_collection(interval_seconds=0) is False
    assert d.drain_on_shutdown() is None


def test_a_failed_write_counts_the_records_it_took_as_dropped(tmp_path):
    """Records leave the ring before the file is written, so a failed write is loss.

    Reporting those as still buffered, or as nothing at all, is how a broken
    destination turns into a clean-looking report.
    """
    d = diag()
    blocked = tmp_path / "occupied"
    blocked.write_text("not a directory")
    d.bind(call_id=5)
    with d.phase("intent_commit", command_kind="end"):
        pass
    before = d.dropped()
    with pytest.raises(OSError):
        d.write_jsonl(blocked / "command-stages.jsonl")
    assert d.dropped() == before + 2
    assert d.snapshot()["write_failures"] == 1
    assert d.snapshot()["buffered"] == 0


def _written(path):
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
