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
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from collections import OrderedDict, deque
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from pathlib import Path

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
# No phase nests inside another, so a reducer may sum them for one command. The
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
# Why one request owner sat in binding wait. `previous_end_barrier` is the wait
# for an earlier run of the same pair to finish settling; `call_session_bind` is
# the wait for the API-owned session request to bind a run to this call. Anything
# else is ordinary run opening.
BINDING_REASONS = ("run_open", "previous_end_barrier", "call_session_bind")
OUTCOMES = ("ok", "error", "timeout", "cancelled", "rejected")
IDENTITY_FIELDS = ("request_id", "call_id", "run_id", "operation_id", "attempt")
DUE_AT_SOURCES = ("database_default_now", "observed_eligible", "committed_transition", "unknown")
_CAPACITY = 20_000

_records: deque[dict] = deque(maxlen=_CAPACITY)
_dropped = 0
_identity: ContextVar[dict | None] = ContextVar("command_stage_identity", default=None)
_session_span: ContextVar[dict | None] = ContextVar("command_stage_session", default=None)
# The innermost open phase, so a nested span can name its own parent instead of
# every call site repeating it. A session opened outside any command phase keeps
# parent_phase=None and is reported as unattributed rather than being charged to
# a command it does not belong to.
_current_phase: ContextVar[str | None] = ContextVar("command_stage_current_phase", default=None)
_binding_reason: ContextVar[str | None] = ContextVar("command_stage_binding_reason", default=None)
_installed: set[int] = set()
_pool_instrumented = False
_UNSET = object()
# When a request first arrived, keyed by the identities it owns. A retry that
# claims the same command later reads this to report the deadline against the
# first request instead of against its own start. Bounded, and holding only a
# monotonic integer per identity.
_FIRST_REQUEST_LIMIT = 20_000
_first_requests: "OrderedDict[tuple[str, object], int]" = OrderedDict()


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
    if len(_records) == _CAPACITY:
        _dropped += 1
    _records.append(record)


def _outcome(exc: BaseException | None) -> str:
    from fastapi import HTTPException

    from app.services.common.capacity import CapacityExceeded

    if exc is None:
        return "ok"
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, (HTTPException, CapacityExceeded)):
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


def mark_binding_reason(reason: str) -> None:
    """Name why this request owner is waiting to be bound.

    The first specific reason wins: a request that waits on an earlier run's end
    barrier and then opens a run is attributed to the barrier it actually waited
    on, not to the step that followed it.
    """
    if reason not in BINDING_REASONS:
        raise ValueError("unknown binding reason")
    if _binding_reason.get() is None:
        _binding_reason.set(reason)


def binding_reason() -> str:
    return _binding_reason.get() or "run_open"


def note_first_request() -> None:
    """Remember when the request owning this identity first arrived.

    Recorded under every identity currently known, first write wins, so a later
    stage that only learns one of those ids can still find the request that
    caused it. This is a monotonic value from this process; a command claimed in
    another process finds nothing here and reports null rather than borrowing a
    wall clock.
    """
    now_ns = time.monotonic_ns()
    identity = current()
    for field in ("call_id", "run_id"):
        value = identity.get(field)
        if value is None:
            continue
        key = (field, value)
        if key not in _first_requests:
            _first_requests[key] = now_ns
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
    return {
        "schema_version": SCHEMA_VERSION,
        "role": ROLE,
        "dropped": _dropped,
        "buffered": len(_records),
        "capacity": _CAPACITY,
        "pool_instrumented": _pool_instrumented,
        "records": [dict(record) for record in _records],
    }


def drain() -> list[dict]:
    records = [dict(record) for record in _records]
    _records.clear()
    return records


def reset() -> None:
    global _dropped
    _records.clear()
    _dropped = 0
    _identity.set(None)
    _binding_reason.set(None)
    _first_requests.clear()


def write_jsonl(path) -> int:
    """Drain to disk outside the request path; callers own the destination."""
    records = drain()
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("a") as handle:
        for record in records:
            handle.write(json.dumps(record, separators=(",", ":")) + "\n")
        handle.write(
            json.dumps(
                {
                    "schema_version": SCHEMA_VERSION,
                    "event": "command_stage_drain",
                    "role": ROLE,
                    "records": len(records),
                    "dropped": _dropped,
                },
                separators=(",", ":"),
            )
            + "\n"
        )
    return len(records)


def drain_on_shutdown() -> int | None:
    """Write the ring when the operator configured a destination, else keep it."""
    path = os.environ.get("COMMAND_STAGE_LOG")
    return write_jsonl(path) if path else None
