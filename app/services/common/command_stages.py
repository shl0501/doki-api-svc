"""Bounded process-local command spans that join request -> command -> execution.

`admission_phases` answers "where did one turn admission spend its time". This
sink answers a different question that no existing evidence can: for one end/
check/session command, which request produced it, when it actually became due,
which consumer claimed it, and how long each stage of its execution held which
resource. It keeps opaque ids only: no message text, SQL parameters, DSNs,
settlement payloads or headers.

Three rules make the reduced report trustworthy.

Every span writes an open record on entry and exactly one terminal record on
exit, so a span lost to cancellation stays visible as a missing end instead of
collapsing into a zero length sample.

`started_ns`/`ended_ns` are this process's monotonic clock. Rows from two
processes are joined by identity, never subtracted from each other. A wall-clock
database default is recorded as `due_at_source="database_default_now"` and is
never presented as the moment a transition became visible.

Records live in a finite in-memory ring. A full ring counts drops, and any drop
fails the reduced report's integrity gate rather than quietly lowering a
percentile.

A ring alone cannot survive a long run, so a collector drains it to the
configured destination on a fixed period, off the request path and off the event
loop. Every drain writes a marker, and the last one is marked `final`. Evidence
that ends without a final marker is incomplete, not clean: the reducer says so
instead of reporting a full ring's worth of survivors as if nothing was lost. A
drain whose write fails counts the records it had already taken as dropped,
because they are gone.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import threading
from collections import OrderedDict, deque
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from pathlib import Path

logger = logging.getLogger(__name__)

SCHEMA_VERSION = 1
ROLE = "api"
PHASES = (
    "intent_commit",
    "dispatch_queue",
    "dispatch_claim",
    "http_send",
    "completion_receive",
    "settlement_commit",
    "observer_wait",
    "response_end",
)
# Only command-scoped phases are additive; observer_wait is concurrent. The
# four nested spans below are children of whichever phase opened them and are
# reported separately for exactly that reason: adding a parent to its own child
# double counts the same wall time.
PHASE_PARENTS = {name: None for name in PHASES}
NESTED_SPANS = ("db_pool_wait", "db_checkout", "runner_wait", "request_owner")
# db_pool_wait is the time spent waiting for permission to open a session, from
# asking for one until a physical connection is in hand. Today that includes the
# per-role semaphore in db_work_budget; once R01 removes the foreground
# semaphore it is pool acquisition alone. db_checkout is the time a real
# connection was actually held, measured from the pool's own checkout/checkin
# events. Neither definition depends on the semaphore existing, and `permit_ns`
# below reports how much of db_pool_wait the semaphore owns while it survives.
NESTED_PARENTS = {name: "phase" for name in NESTED_SPANS}
COMMAND_KINDS = ("session", "end", "check")
REQUEST_OWNER_SEGMENTS = ("preparation", "binding", "upstream", "stream", "cleanup")
REJECTION_SEGMENTS = REQUEST_OWNER_SEGMENTS + ("unknown",)
# Why one request owner sat in binding wait, decomposed far enough to name an
# owner. `previous_call_barrier` is the wait for an earlier run of the same pair
# to finish settling. The other four split what R00 recorded as one undivided
# `call_session_bind`: `session_due` is time the session command was not
# executing at all (never claimed, between attempts, or backing off) and belongs
# to API dispatch; `session_http` and `identity_lookup` are remote waits on Chat;
# `binding_commit` is this API's own bind transaction. Anything else is ordinary
# run opening.
BINDING_REASONS = (
    "run_open",
    "previous_call_barrier",
    "session_due",
    "session_http",
    "identity_lookup",
    "binding_commit",
)
# The stages a session command publishes about itself so that requests waiting on
# a different task can attribute their own wait to measured time rather than to
# whatever the command happened to be doing when they last looked.
SESSION_COMMAND_STAGES = ("session_http", "identity_lookup", "binding_commit")
OUTCOMES = ("ok", "error", "timeout", "cancelled", "rejected")
IDENTITY_FIELDS = ("request_id", "call_id", "run_id", "operation_id", "attempt")
DUE_AT_SOURCES = ("database_default_now", "observed_eligible", "committed_transition", "unknown")
_CAPACITY = 20_000

_records: deque[dict] = deque(maxlen=_CAPACITY)
_dropped = 0
# The ring is written from the event loop and drained by the collector thread,
# so both sides take this lock. It is held only around the deque itself, never
# across a file write.
_lock = threading.Lock()
_drains = 0
_write_failures = 0
_collector: asyncio.Task | None = None
_collector_stop: asyncio.Event | None = None
# Serialize drains without holding the request-path ring lock during disk I/O.
_writer_lock = threading.Lock()
# How often the collector empties the ring. Short enough that a run producing
# records far faster than the ring holds them still loses nothing, long enough
# that the write stays rare compared with the work it observes.
DEFAULT_COLLECT_SECONDS = 5.0
# Upper bound on joining the collector at shutdown. Long enough for any real
# append; short enough that a blocked local write cannot hold a process open.
DEFAULT_STOP_TIMEOUT_SECONDS = 10.0


def _note_join_timeout() -> None:
    """A join that timed out is a write the evidence cannot vouch for."""
    global _write_failures
    with _lock:
        _write_failures += 1
_identity: ContextVar[dict | None] = ContextVar("command_stage_identity", default=None)
_session_span: ContextVar[dict | None] = ContextVar("command_stage_session", default=None)
# The innermost open phase, so a nested span can name its own parent instead of
# every call site repeating it. A session opened outside any command phase keeps
# parent_phase=None and is reported as unattributed rather than being charged to
# a command it does not belong to.
_current_phase: ContextVar[str | None] = ContextVar("command_stage_current_phase", default=None)
# Measured nanoseconds per binding reason for the request owner running in this
# context. A duration, never a sample: a reason is only credited with time it was
# actually observed to hold.
_binding_waits: ContextVar[dict | None] = ContextVar("command_stage_binding_waits", default=None)
_installed: set[int] = set()
_pool_instrumented = False
_UNSET = object()
# When a request first arrived, keyed by the identities it owns. A retry that
# claims the same command later reads this to report the deadline against the
# first request instead of against its own start. Bounded, and holding only a
# monotonic integer per identity.
_FIRST_REQUEST_LIMIT = 20_000
_first_requests: "OrderedDict[tuple[str, object], int]" = OrderedDict()
# What each call's session command was doing, published by the dispatch consumer
# that runs it and read by the requests waiting on that call. Bounded in both
# directions: a finite number of calls, a finite number of attempts per call.
_SESSION_PROGRESS_LIMIT = 4_096
_SESSION_STAGE_LIMIT = 32
_session_progress: "OrderedDict[object, deque]" = OrderedDict()


def current_phase() -> str | None:
    return _current_phase.get()


def _parent(parent_phase) -> str | None:
    if parent_phase is _UNSET:
        return _current_phase.get()
    if parent_phase is not None and parent_phase not in PHASES:
        raise ValueError("unknown command stage phase")
    return parent_phase


def _emit(record: dict) -> None:
    global _dropped
    with _lock:
        if len(_records) == _CAPACITY:
            _dropped += 1
        _records.append(record)


def _outcome(exc: BaseException | None) -> str:
    from fastapi import HTTPException

    from app.errors import DomainError

    if exc is None:
        return "ok"
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    if isinstance(exc, TimeoutError):
        return "timeout"
    # 업무 거절(DomainError — 용량 초과 `CapacityExceeded` 포함)과 아직 남은 HTTPException.
    if isinstance(exc, (HTTPException, DomainError)):
        return "rejected"
    return "error"


def _blank() -> dict:
    return {name: None for name in IDENTITY_FIELDS}


def current() -> dict:
    bound = _identity.get()
    return dict(bound) if bound is not None else _blank()


def _known(values: dict) -> dict:
    unknown = set(values) - set(IDENTITY_FIELDS)
    if unknown:
        raise ValueError("unknown command identity field")
    return {key: value for key, value in values.items() if value is not None}


def bind(**values) -> None:
    """Replace this task's identity. Unsupplied fields stay null, never invented."""
    _identity.set({**_blank(), **_known(values)})
    # A new command or request starts a new binding accounting. Carrying the
    # previous one over would credit this owner with another owner's wait. The
    # dictionary is installed now rather than on first use so that a helper
    # awaited in a child task still accumulates into the owner that spawned it.
    _binding_waits.set({})


def rebind(**values) -> None:
    """Adopt ids learned mid-flight without discarding the ones already known."""
    _identity.set({**current(), **_known(values)})


@contextmanager
def identity(**values):
    token = _identity.set({**current(), **_known(values)})
    try:
        yield
    finally:
        _identity.reset(token)


def link(**values) -> None:
    """Emit the association row that joins an identity learned later to this one.

    Task 1 keeps unknown identities null rather than guessing them; this record is
    how a later stage connects its own id back to the request that caused it.
    """
    learned = _known(values)
    _emit(
        {
            "schema_version": SCHEMA_VERSION,
            "event": "command_stage_link",
            "role": ROLE,
            **current(),
            "learned": {key: learned.get(key) for key in IDENTITY_FIELDS},
            "at_ns": time.monotonic_ns(),
        }
    )


def _base(**extra) -> dict:
    return {"schema_version": SCHEMA_VERSION, "role": ROLE, **current(), **extra}


@contextmanager
def phase(name: str, *, command_kind: str | None = None, reason: str | None = None, **extra):
    if name not in PHASES:
        raise ValueError("unknown command stage phase")
    if command_kind is not None and command_kind not in COMMAND_KINDS:
        raise ValueError("unknown command kind")
    started_ns = time.monotonic_ns()
    opened = current()
    _emit(
        _base(
            event="command_stage_open",
            phase=name,
            command_kind=command_kind,
            reason=reason,
            started_ns=started_ns,
            **extra,
        )
    )
    outcome = "ok"
    token = _current_phase.set(name)
    try:
        yield
    except BaseException as exc:
        outcome = _outcome(exc)
        raise
    finally:
        _current_phase.reset(token)
        # The attempt is re-read so a span that learned its attempt mid-flight
        # closes against the identity it actually ran with. An expired lease that
        # is reclaimed arrives here as a different attempt, which is how the
        # reducer keeps retries apart instead of averaging them together.
        #
        # The other identity fields keep their open-time values so open and close
        # still pair on the same key. Anything the span learned while running is
        # published beside them as `learned`, never silently substituted.
        closing = current()
        _emit(
            {
                "schema_version": SCHEMA_VERSION,
                "event": "command_stage",
                "role": ROLE,
                **{
                    key: closing[key] if key == "attempt" and opened["attempt"] is None
                    else opened[key]
                    for key in IDENTITY_FIELDS
                },
                "learned": {
                    key: closing[key]
                    for key in IDENTITY_FIELDS
                    if closing[key] != opened[key]
                },
                "phase": name,
                "command_kind": command_kind,
                "reason": reason,
                "started_ns": started_ns,
                "ended_ns": time.monotonic_ns(),
                "outcome": outcome,
                **extra,
            }
        )


@contextmanager
def nested(span: str, *, parent_phase=_UNSET, reason: str | None = None, segment: str | None = None):
    """Record a child of `parent_phase`; the reducer never sums it into its parent."""
    if span not in NESTED_SPANS:
        raise ValueError("unknown command stage nested span")
    parent_phase = _parent(parent_phase)
    if segment is not None and segment not in REQUEST_OWNER_SEGMENTS:
        raise ValueError("unknown request owner segment")
    started_ns = time.monotonic_ns()
    fields = dict(span=span, parent_phase=parent_phase, reason=reason, segment=segment)
    _emit(_base(event="command_stage_nested_open", started_ns=started_ns, **fields))
    outcome = "ok"
    try:
        yield
    except BaseException as exc:
        outcome = _outcome(exc)
        raise
    finally:
        _emit(
            _base(
                event="command_stage_nested",
                started_ns=started_ns,
                ended_ns=time.monotonic_ns(),
                outcome=outcome,
                **fields,
            )
        )


def emit_nested(span: str, *, started_ns: int, ended_ns: int | None, parent_phase=_UNSET,
                outcome: str = "ok", reason: str | None = None, segment: str | None = None,
                **extra) -> None:
    """Write an already measured nested span, keeping the missing-end contract.

    `ended_ns=None` means the span never reached its end. It is published as a
    missing sample, never as a zero millisecond one.
    """
    if span not in NESTED_SPANS:
        raise ValueError("unknown command stage nested span")
    parent_phase = _parent(parent_phase)
    if outcome not in OUTCOMES:
        raise ValueError("unknown command stage outcome")
    fields = dict(span=span, parent_phase=parent_phase, reason=reason, segment=segment)
    _emit(_base(event="command_stage_nested_open", started_ns=started_ns, **fields))
    if ended_ns is not None:
        _emit(
            _base(
                event="command_stage_nested",
                started_ns=started_ns,
                ended_ns=ended_ns,
                outcome=outcome,
                **fields,
                **extra,
            )
        )


def add_binding_wait(reason: str, nanoseconds: int) -> None:
    """Credit one binding reason with time this owner was measured waiting on it.

    Reasons accumulate rather than compete, so an owner that waits on an earlier
    call's barrier and then on its own session bind reports both. A reason that
    was never measured stays absent instead of appearing as a zero.
    """
    if reason not in BINDING_REASONS:
        raise ValueError("unknown binding reason")
    if nanoseconds <= 0:
        return
    waits = _binding_waits.get()
    if waits is None:
        waits = {}
        _binding_waits.set(waits)
    waits[reason] = waits.get(reason, 0) + int(nanoseconds)


@contextmanager
def binding_wait(reason: str):
    """Measure one stretch of binding wait against `reason`."""
    if reason not in BINDING_REASONS:
        raise ValueError("unknown binding reason")
    started_ns = time.monotonic_ns()
    try:
        yield
    finally:
        add_binding_wait(reason, time.monotonic_ns() - started_ns)


def binding_breakdown() -> dict:
    """Milliseconds per reason for this owner, in declaration order."""
    waits = _binding_waits.get() or {}
    return {reason: waits[reason] / 1e6 for reason in BINDING_REASONS if reason in waits}


def binding_reason() -> str:
    """The reason that held this owner longest, not the one it last looked at.

    A single label cannot describe a wait that moved through several stages, so
    it names the dominant one and `binding_breakdown()` carries the rest. Ties go
    to the earlier reason in `BINDING_REASONS`, which keeps the answer stable.
    """
    waits = _binding_waits.get() or {}
    if not waits:
        return "run_open"
    return max(waits, key=lambda reason: (waits[reason], -BINDING_REASONS.index(reason)))


def _session_stages(call_id):
    stages = _session_progress.get(call_id)
    if stages is None:
        stages = deque(maxlen=_SESSION_STAGE_LIMIT)
        _session_progress[call_id] = stages
        while len(_session_progress) > _SESSION_PROGRESS_LIMIT:
            _session_progress.popitem(last=False)
    else:
        _session_progress.move_to_end(call_id)
    return stages


@contextmanager
def session_command_stage(call_id, stage: str):
    """Publish, for waiters on this call, what its session command is doing now.

    Registry only: the command's own duration is already a phase record, and
    emitting it twice would let a reducer count the same wall time twice.
    """
    if stage not in SESSION_COMMAND_STAGES:
        raise ValueError("unknown session command stage")
    entry = [stage, time.monotonic_ns(), None]
    _session_stages(call_id).append(entry)
    try:
        yield
    finally:
        entry[2] = time.monotonic_ns()


def absorb_session_wait(call_id, *, started_ns: int) -> None:
    """Split one request's wait for a call binding by what the command was doing.

    Overlap is computed against measured stage intervals, so this is a duration
    decomposition and not a sample taken at one instant. Whatever the window is
    not covered by a published stage is time the command was not executing, which
    is `session_due` and belongs to API dispatch rather than to Chat.

    Stages of one call do not normally overlap, because one lease owner runs them
    in order. An expired lease can put two attempts on the same call, and then the
    overlapping time is credited to both reasons and the negative remainder is
    dropped rather than subtracted from `session_due`. The result stays an
    attribution of the wait, not an exact partition of it.
    """
    ended_ns = time.monotonic_ns()
    window = ended_ns - started_ns
    if window <= 0:
        return
    covered = 0
    for stage, stage_started_ns, stage_ended_ns in _session_progress.get(call_id, ()):
        overlap = min(ended_ns, stage_ended_ns or ended_ns) - max(started_ns, stage_started_ns)
        if overlap > 0:
            add_binding_wait(stage, overlap)
            covered += overlap
    add_binding_wait("session_due", window - covered)


def note_first_request() -> None:
    """Remember when the request owning this identity first arrived.

    Arrival is captured once per request and then carried, unchanged, to every
    identity that request later learns. The first call reads the clock; a call
    that shares an identity with an earlier one republishes that earlier instant
    under the newly learned key instead of taking a second reading. Without
    that, a request that arrives under its call id and only learns its run id
    after the intent commit would hand dispatch - which normally knows the run
    id alone - a timestamp taken after acceptance, locking and commit, and the
    deadline comparison would silently drop that delay.

    First write still wins per key, so a later request against the same call
    cannot move an arrival that is already recorded. This is a monotonic value
    from this process; a command claimed in another process finds nothing here
    and reports null rather than borrowing a wall clock.
    """
    identity = current()
    keys = [
        (field, identity[field])
        for field in ("call_id", "run_id")
        if identity.get(field) is not None
    ]
    known = [_first_requests[key] for key in keys if key in _first_requests]
    arrival = min(known) if known else time.monotonic_ns()
    for key in keys:
        if key not in _first_requests:
            _first_requests[key] = arrival
            while len(_first_requests) > _FIRST_REQUEST_LIMIT:
                _first_requests.popitem(last=False)


def first_request_ns() -> int | None:
    """The earliest arrival known for this identity, or None when unknown."""
    identity = current()
    found = [
        _first_requests[(field, identity[field])]
        for field in ("call_id", "run_id")
        if identity.get(field) is not None and (field, identity[field]) in _first_requests
    ]
    return min(found) if found else None


def rejection(*, segment: str, reason: str | None, phase: str | None = None) -> None:
    """Count an instantaneous refusal, which is never a duration sample.

    A rejection holds nothing, so publishing it as a span with a missing end
    would make it indistinguishable from telemetry that was actually lost. It is
    counted on its own instead.
    """
    if segment not in REJECTION_SEGMENTS:
        raise ValueError("unknown request owner segment")
    if phase is not None and phase not in PHASES:
        raise ValueError("unknown command stage phase")
    _emit(
        _base(
            event="command_stage_rejection",
            segment=segment,
            reason=reason,
            phase=phase,
            at_ns=time.monotonic_ns(),
        )
    )


def readiness(*, command_kind: str | None = None, due_at_source: str,
              eligible_observed_ns: int | None = None,
              ready_commit_ns: int | None = None,
              due_age_ms: float | None = None) -> None:
    """Separate "this consumer first saw it due" from "the ready transition committed".

    A row whose `available_at` is a database wall-clock default carries
    `due_at_source="database_default_now"`: it says when the row claims to have
    become due, not when any process could observe it. `ready_commit_ns` is only
    filled in when this process itself committed the transition, and stays null
    otherwise instead of borrowing the wall clock.
    """
    if due_at_source not in DUE_AT_SOURCES:
        raise ValueError("unknown due_at source")
    if command_kind is not None and command_kind not in COMMAND_KINDS:
        raise ValueError("unknown command kind")
    _emit(
        _base(
            event="command_stage_readiness",
            command_kind=command_kind,
            due_at_source=due_at_source,
            eligible_observed_ns=eligible_observed_ns,
            ready_commit_ns=ready_commit_ns,
            due_age_ms=due_age_ms,
        )
    )


def deadline(*, command_kind: str | None = None, absolute_deadline_ns: int,
             budget_seconds: float, budget_scope: str = "attempt",
             request_budget_seconds: float | None = None) -> None:
    """Track the deadline this attempt ran under against the first request's.

    `budget_scope="attempt"` is an observation, not a policy: it says this
    attempt received a fresh budget rather than the remaining share of the
    originating request's absolute deadline. The originating request's arrival is
    looked up from this process's own record of it, so `first_request_ns` and
    `request_deadline_ns` stay null when the chain does not reach it rather than
    being reconstructed from a wall clock. `exceeds_request_deadline` is only a
    bool when both deadlines are known.
    """
    if command_kind is not None and command_kind not in COMMAND_KINDS:
        raise ValueError("unknown command kind")
    if budget_scope not in ("attempt", "first_request"):
        raise ValueError("unknown deadline budget scope")
    first_ns = first_request_ns()
    request_deadline_ns = (
        first_ns + int(request_budget_seconds * 1e9)
        if first_ns is not None and request_budget_seconds is not None
        else None
    )
    _emit(
        _base(
            event="command_stage_deadline",
            command_kind=command_kind,
            absolute_deadline_ns=absolute_deadline_ns,
            first_request_ns=first_ns,
            request_deadline_ns=request_deadline_ns,
            request_budget_seconds=request_budget_seconds,
            exceeds_request_deadline=(
                absolute_deadline_ns > request_deadline_ns
                if request_deadline_ns is not None
                else None
            ),
            budget_seconds=budget_seconds,
            budget_scope=budget_scope,
            observed_ns=time.monotonic_ns(),
        )
    )


def install(engine) -> bool:
    """Attach pool listeners once per engine so db_checkout is the pool's own truth.

    Diagnostics must never decide whether the process starts, so a target that
    does not publish these events leaves connection timing unavailable and says
    so in the snapshot instead of raising.
    """
    global _pool_instrumented
    from sqlalchemy import event, exc

    sync_engine = getattr(engine, "sync_engine", engine)
    if id(sync_engine) in _installed:
        return _pool_instrumented
    _installed.add(id(sync_engine))

    def _checkout(dbapi_connection, record, proxy):
        span = _session_span.get()
        if span is not None and span["acquired_ns"] is None:
            span["acquired_ns"] = time.monotonic_ns()

    def _checkin(dbapi_connection, record):
        span = _session_span.get()
        if span is not None and span["acquired_ns"] is not None:
            span["released_ns"] = time.monotonic_ns()

    try:
        event.listen(sync_engine, "checkout", _checkout)
        event.listen(sync_engine, "checkin", _checkin)
    except (exc.InvalidRequestError, exc.ArgumentError, AttributeError):
        _pool_instrumented = False
        return False
    _pool_instrumented = True
    return True


def pool_instrumented() -> bool:
    return _pool_instrumented


def mark_permit() -> None:
    """Note when permission to open a session was granted, inside db_pool_wait.

    This is evidence about one component of the wait, not its definition. When
    R01 deletes the foreground semaphore this simply stops being recorded on that
    path and db_pool_wait keeps measuring the same thing.
    """
    span = _session_span.get()
    if span is not None and span["permit_ns"] is None:
        span["permit_ns"] = time.monotonic_ns()


@asynccontextmanager
async def db_session(*, parent_phase=_UNSET, role: str | None = None):
    """Split waiting for a session from holding a connection, for one session.

    Wraps the caller's own session context so the caller keeps its transaction
    and cleanup semantics unchanged. A session that never received a connection
    reports a missing db_pool_wait end and no db_checkout sample at all.
    """
    parent_phase = _parent(parent_phase)
    span = {"acquired_ns": None, "released_ns": None, "permit_ns": None}
    token = _session_span.set(span)
    started_ns = time.monotonic_ns()
    outcome = "ok"
    try:
        yield span
    except BaseException as exc:
        outcome = _outcome(exc)
        raise
    finally:
        _session_span.reset(token)
        ended_ns = time.monotonic_ns()
        acquired_ns = span["acquired_ns"]
        emit_nested(
            "db_pool_wait",
            parent_phase=parent_phase,
            started_ns=started_ns,
            ended_ns=acquired_ns,
            outcome=outcome,
            reason=role,
            permit_ns=span["permit_ns"],
            pool_instrumented=_pool_instrumented,
        )
        if acquired_ns is not None:
            emit_nested(
                "db_checkout",
                parent_phase=parent_phase,
                started_ns=acquired_ns,
                ended_ns=span["released_ns"] if span["released_ns"] is not None else ended_ns,
                outcome=outcome,
                reason=role,
                released_observed=span["released_ns"] is not None,
            )


def dropped() -> int:
    return _dropped


def snapshot() -> dict:
    with _lock:
        records = [dict(record) for record in _records]
    return {
        "schema_version": SCHEMA_VERSION,
        "role": ROLE,
        "dropped": _dropped,
        "buffered": len(records),
        "capacity": _CAPACITY,
        "drains": _drains,
        "write_failures": _write_failures,
        "pool_instrumented": _pool_instrumented,
        "records": records,
    }


def drain() -> list[dict]:
    """Take everything buffered now. `_dropped` is cumulative and is not reset."""
    with _lock:
        records = [dict(record) for record in _records]
        _records.clear()
    return records


def reset() -> None:
    global _dropped, _drains, _write_failures
    with _lock:
        _records.clear()
    _dropped = 0
    _drains = 0
    _write_failures = 0
    _identity.set(None)
    _binding_waits.set(None)
    _session_progress.clear()
    _first_requests.clear()


def write_jsonl(path, *, final: bool = False) -> int:
    """Drain to disk outside the request path; callers own the destination.

    The marker carries this process's identity and whether it is the last drain,
    so a reducer can tell "this process finished and said so" from "this file
    just stops". A write that fails loses records this call already took out of
    the ring, so they are counted as drops rather than forgotten.
    """
    with _writer_lock:
        global _drains, _dropped, _write_failures
        records = drain()
        destination = Path(path)
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("a") as handle:
                for record in records:
                    handle.write(json.dumps(record, separators=(",", ":")) + "\n")
                _drains += 1
                handle.write(
                    json.dumps(
                        {
                            "schema_version": SCHEMA_VERSION,
                            "event": "command_stage_drain",
                            "role": ROLE,
                            "records": len(records),
                            "dropped": _dropped,
                            "final": final,
                            "sequence": _drains,
                            "pid": os.getpid(),
                            "write_failures": _write_failures,
                        },
                        separators=(",", ":"),
                    )
                    + "\n"
                )
        except Exception:
            with _lock:
                _write_failures += 1
                _dropped += len(records)
            raise
        return len(records)


def destination() -> str | None:
    return os.environ.get("COMMAND_STAGE_LOG") or None


async def _collect(interval_seconds: float, path: str, stop: asyncio.Event) -> None:
    """One bounded batch at a time; stopping wakes the timer and joins the writer."""
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval_seconds)
            return
        except TimeoutError:
            pass
        if stop.is_set():
            return
        try:
            await asyncio.to_thread(write_jsonl, path)
        except Exception:
            logger.exception("command_stage.collect_failed")


def start_collection(*, interval_seconds: float | None = None) -> bool:
    """Start one off-request-path collector when a destination is configured."""
    global _collector, _collector_stop
    path = destination()
    if path is None or (_collector is not None and not _collector.done()):
        return False
    interval = interval_seconds if interval_seconds is not None else DEFAULT_COLLECT_SECONDS
    _collector_stop = asyncio.Event()
    _collector = asyncio.create_task(_collect(interval, path, _collector_stop))
    return True


async def stop_collection(*, join_timeout_seconds: float | None = None) -> None:
    """Wake and join, never cancel an executor write that is already running.

    Concurrent callers join the same task. Cancellation of a caller is deferred
    until the writer has completed (including recording any loss). The join is
    bounded: a local append that blocks indefinitely must not turn a shutdown
    into a hang, so after the timeout the collector is left to finish on its own
    and the timeout is recorded as a write failure the integrity gate will see.
    """
    global _collector, _collector_stop
    collector = _collector
    if collector is None:
        return
    _collector_stop.set()
    timeout = DEFAULT_STOP_TIMEOUT_SECONDS if join_timeout_seconds is None else join_timeout_seconds
    deadline = time.monotonic() + timeout
    cancelled = False
    while not collector.done():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            logger.warning("command_stage.collector_join_timeout timeout_seconds=%s", timeout)
            _note_join_timeout()
            if _collector is collector:
                _collector = None
                _collector_stop = None
            if cancelled:
                raise asyncio.CancelledError
            return
        try:
            await asyncio.wait_for(asyncio.shield(collector), timeout=remaining)
        except TimeoutError:
            continue
        except asyncio.CancelledError:
            cancelled = True
    if _collector is collector:
        _collector = None
        _collector_stop = None
    collector.result()
    if cancelled:
        raise asyncio.CancelledError


def drain_on_shutdown() -> int | None:
    """Write the ring one last time and mark the evidence complete."""
    path = destination()
    return write_jsonl(path, final=True) if path else None


async def stop_and_drain() -> int | None:
    """Join the collector, then mark the evidence complete even under cancellation.

    A cancelled shutdown makes `stop_collection()` re-raise that cancellation.
    Skipping the final drain there would leave a file that simply stops, and the
    gate would read live evidence as incomplete. Draining from `finally` keeps
    the marker and still hands the cancellation back to the caller.
    """
    try:
        await stop_collection()
    finally:
        written = drain_on_shutdown()
    return written
