"""Bounded process-local admission spans that keep opaque ids and nothing else.

The existing completion/receipt sinks aggregate durations without identity, so
they cannot answer which seconds belonged to which request. This sink keeps the
correlation needed to join request -> turn -> job/attempt and keeps nothing
else: no message text, SQL parameters, DSNs or headers.

Every span writes an open record on entry and exactly one terminal record on
exit, so a span lost to cancellation stays visible as a missing end instead of
collapsing into a zero length sample. Records stay in a finite in-memory ring
and the request path never writes to disk. A full ring counts drops, and any
drop makes the reduced report fail its integrity gate rather than silently
lowering a percentile.
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from pathlib import Path
from uuid import uuid4

SCHEMA_VERSION = 1
ROLE = "api"
PHASES = ("context", "admission_tx", "upstream_headers", "accepted_commit")
# No API phase nests inside another one, so a reducer may sum them. Pool wait and
# pool hold are children of whichever phase opened the session and are reported
# separately for that reason.
PHASE_PARENTS = {name: None for name in PHASES}
OUTCOMES = ("ok", "error", "timeout", "cancelled", "rejected")
_CAPACITY = 20_000

_records: deque[dict] = deque(maxlen=_CAPACITY)
_dropped = 0
_correlation: ContextVar[tuple[str, int | None] | None] = ContextVar(
    "admission_correlation", default=None
)
_session_span: ContextVar[dict | None] = ContextVar("admission_session_span", default=None)
_installed: set[int] = set()
_pool_instrumented = False


def _emit(record: dict) -> None:
    global _dropped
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


@contextmanager
def correlation(correlation_id: str, *, attempt: int | None = None):
    """Bind the identity later records inherit; ids only, never request bodies."""
    if not isinstance(correlation_id, str) or not correlation_id.strip():
        raise ValueError("correlation id must be a non-empty string")
    token = _correlation.set((correlation_id, attempt))
    try:
        yield
    finally:
        _correlation.reset(token)


def bind(correlation_id: str | None, *, attempt: int | None = None) -> None:
    """Bind inside a request task, whose context copy dies with the request.

    A handler that has no upstream request id still needs a stable local key, so
    an opaque per-call value is used instead of inventing a turn or job id.
    """
    if not correlation_id:
        correlation_id = "local-" + uuid4().hex
    _correlation.set((correlation_id, attempt))


def rebind(correlation_id: str | None = None, *, attempt: int | None = None) -> None:
    """Adopt the durable turn id (and its attempt) once admission created one."""
    current = _correlation.get()
    if current is None:
        return
    _correlation.set(
        (
            correlation_id if correlation_id is not None else current[0],
            attempt if attempt is not None else current[1],
        )
    )


def _identity() -> tuple[str, int | None]:
    current = _correlation.get()
    return current if current is not None else ("unbound", None)


def link(*, turn_id=None, generation_job_id=None, attempt=None) -> None:
    """Join the pre-turn request correlation to the ids created during admission."""
    correlation_id, bound_attempt = _identity()
    _emit(
        {
            "schema_version": SCHEMA_VERSION,
            "event": "admission_link",
            "role": ROLE,
            "correlation_id": correlation_id,
            "turn_id": turn_id,
            "generation_job_id": generation_job_id,
            "attempt": attempt if attempt is not None else bound_attempt,
            "at_ns": time.monotonic_ns(),
        }
    )


@contextmanager
def phase(name: str):
    if name not in PHASES:
        raise ValueError("unknown admission phase")
    correlation_id, attempt = _identity()
    started_ns = time.monotonic_ns()
    _emit(
        {
            "schema_version": SCHEMA_VERSION,
            "event": "admission_phase_open",
            "role": ROLE,
            "phase": name,
            "correlation_id": correlation_id,
            "attempt": attempt,
            "started_ns": started_ns,
        }
    )
    outcome = "ok"
    try:
        yield
    except BaseException as exc:
        outcome = _outcome(exc)
        raise
    finally:
        # The attempt is re-read so a span that learned its attempt mid-flight
        # closes against the identity it actually ran with.
        _emit(
            {
                "schema_version": SCHEMA_VERSION,
                "event": "admission_phase",
                "role": ROLE,
                "phase": name,
                "correlation_id": correlation_id,
                "attempt": _identity()[1] if attempt is None else attempt,
                "started_ns": started_ns,
                "ended_ns": time.monotonic_ns(),
                "outcome": outcome,
            }
        )


def install(engine) -> bool:
    """Attach pool and transaction listeners once per engine.

    Diagnostics must never decide whether the process starts, so a target that
    does not publish these events leaves pool timing unavailable and says so in
    the snapshot instead of raising.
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

    def _commit(conn):
        span = _session_span.get()
        if span is not None:
            span["commits"] += 1

    def _rollback(conn):
        span = _session_span.get()
        if span is not None:
            span["rollbacks"] += 1

    try:
        event.listen(sync_engine, "checkout", _checkout)
        event.listen(sync_engine, "checkin", _checkin)
        event.listen(sync_engine, "commit", _commit)
        event.listen(sync_engine, "rollback", _rollback)
    except (exc.InvalidRequestError, exc.ArgumentError, AttributeError):
        _pool_instrumented = False
        return False
    _pool_instrumented = True
    return True


def pool_instrumented() -> bool:
    return _pool_instrumented


@asynccontextmanager
async def db_session(context, *, phase_name: str):
    """Separate pool queueing from connection occupancy for one admission session.

    `context` is an already created session context manager so the caller keeps
    its own transaction wrapper. Wait is the time before the pool handed over a
    connection; hold is checkout to checkin and never includes network waits that
    happen outside the session.
    """
    span = {"acquired_ns": None, "released_ns": None, "commits": 0, "rollbacks": 0}
    token = _session_span.set(span)
    correlation_id, attempt = _identity()
    started_ns = time.monotonic_ns()
    outcome = "ok"
    try:
        async with context as session:
            yield session
    except BaseException as exc:
        outcome = _outcome(exc)
        raise
    finally:
        _session_span.reset(token)
        ended_ns = time.monotonic_ns()
        released_ns = span["released_ns"] or ended_ns
        _emit(
            {
                "schema_version": SCHEMA_VERSION,
                "event": "admission_db_session",
                "role": ROLE,
                "phase": phase_name,
                "correlation_id": correlation_id,
                "attempt": attempt,
                "started_ns": started_ns,
                "acquired_ns": span["acquired_ns"],
                "released_ns": released_ns if span["acquired_ns"] is not None else None,
                "ended_ns": ended_ns,
                "commits": span["commits"],
                "rollbacks": span["rollbacks"],
                "outcome": outcome,
            }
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
                    "event": "admission_phase_drain",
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
    path = os.environ.get("ADMISSION_PHASE_LOG")
    return write_jsonl(path) if path else None
