"""R00 command-stage evidence: the sink's contract and dispatch selection order.

Execution order is fixed with `asyncio.Event`, so nothing here depends on how
fast the host happens to be. No load is generated and no database is used.
"""

import asyncio
import json
from collections import deque
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest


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
        identity=RunIdentity(run_id, 1, 2, uuid4(), None),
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

        @asynccontextmanager
        async def session(factory, *, role=None):
            yield Session()

        budget = BoundedBudget(
            CONSUMERS, max_waiters=None, wait_seconds=None, name="r00_test_lane"
        )
        monkeypatch.setattr(worker, "_session", session)
        monkeypatch.setattr(worker, "_worker_for", lambda _: None)
        monkeypatch.setattr(worker, "execution_budget", lambda: budget)

        async def claim_session(db, *, now, lease_seconds):
            return self.sessions.popleft() if self.sessions else None

        async def claim_run(db, *, now, lease_seconds, run_id=None):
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

    async def _run_session(self, factory, claim):
        await self._hold(("session", claim.call_id))
        return True

    async def _run_end(self, factory, claim):
        from app.services.conversation.finalization_types import AttemptOutcome

        await self._hold(("end", claim.identity.run_id))
        return AttemptOutcome.SUCCEEDED

    def open(self, key):
        self.gates.setdefault(key, asyncio.Event()).set()

    async def consumers(self):
        async def consume():
            # The same alternation the real fixed consumer loop uses.
            prefer_session = False
            while True:
                prefer_session = not prefer_session
                if not await self.worker.run_one_due(None, prefer_session=prefer_session):
                    return

        return [asyncio.create_task(consume()) for _ in range(CONSUMERS)]


async def _settle():
    """Let every runnable task reach its next await without advancing a clock."""
    for _ in range(20):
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


async def test_a_returned_slot_is_assigned_by_consumer_alternation_not_by_due_age(
    monkeypatch,
):
    """Record which due set a returned slot actually picks when both are waiting.

    `_consume` flips its own `prefer_session` flag on every pass, so the choice
    follows where that one consumer is in its alternation, not how long either
    kind has been due. Here the freed consumer took its first claim on a
    prefer_session pass, so its next pass is the other way round and it takes a
    second end while a session has been due at least as long.

    R03 owns deciding whether that is the policy it wants. R00 only records that
    the current answer does not depend on due age.
    """
    harness = _Harness(monkeypatch)
    harness.ends.extend(_end_claim(f"run-{index}") for index in range(CONSUMERS))
    tasks = await harness.consumers()
    await harness.entered.wait()

    # Both kinds are due before any slot is returned, and the session was made due
    # first, so due age would select it under an age-ordered policy.
    harness.sessions.append(_session_claim(99))
    harness.ends.append(_end_claim("run-late"))
    await _settle()
    assert harness.selection == [("end", f"run-{index}") for index in range(CONSUMERS)]

    harness.open(("end", "run-0"))
    await _settle()
    assert harness.selection[CONSUMERS] == ("end", "run-late")

    # The session is still due and still unclaimed; only the next returned slot
    # whose alternation lands on prefer_session picks it up.
    assert ("session", 99) not in harness.selection
    harness.open(("end", "run-1"))
    await _settle()
    assert harness.selection[CONSUMERS + 1] == ("session", 99)

    for key in list(harness.gates):
        harness.open(key)
    await _settle()
    for key in list(harness.gates):
        harness.open(key)
    await asyncio.wait_for(asyncio.gather(*tasks), 10)
