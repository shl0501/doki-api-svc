"""Bounded process-local completion timings; never stores identities or payloads."""
import asyncio
from copy import deepcopy
import time
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from app.services.common.worker_timing import LOOP_BATCH_LIMIT
from app.services.common.capacity import CapacityExceeded

PHASES = frozenset({'loop', 'permit', 'ack_batch', 'pending_lookup', 'remote_claim', 'local_claim', 'closed_reconciliation', 'readiness', 'apply', 'retry', 'release', 'backoff'})
OUTCOMES = frozenset({'requested', 'acquired', 'completed', 'error', 'timeout', 'cancelled', 'rejected'})
_LIMIT = 1_000_000
_recent = deque(maxlen=64)
_counters = {}
_trace = ContextVar('completion_phase_trace', default=None)


@dataclass(slots=True)
class Measurement:
    count: int = 0


def _outcome(exc):
    if isinstance(exc, asyncio.CancelledError):
        return 'cancelled'
    if isinstance(exc, TimeoutError):
        return 'timeout'
    if isinstance(exc, CapacityExceeded):
        return 'rejected'
    return 'error'


def _record(name, outcome, started, count=0, interrupted=None, scheduled_ms=0, trigger_outcome=None, duration_kind="phase"):
    if name not in PHASES or outcome not in OUTCOMES or trigger_outcome not in OUTCOMES | {None}:
        raise ValueError("unknown completion diagnostic label")
    elapsed = min(86_400_000.0, max(0.0, (time.monotonic() - started) * 1000))
    key = name + '.' + outcome
    aggregate = _counters.setdefault(key, {'events': 0, 'items': 0, 'duration_ms_total': 0.0, 'duration_ms_max': 0.0, 'scheduled_ms_total': 0.0})
    count = min(LOOP_BATCH_LIMIT, max(0, count))
    aggregate['events'] = min(_LIMIT, aggregate['events'] + 1)
    aggregate['items'] = min(_LIMIT, aggregate['items'] + count)
    aggregate['duration_ms_total'] = min(1e12, aggregate['duration_ms_total'] + elapsed)
    scheduled_ms = min(86_400_000.0, max(0.0, scheduled_ms))
    aggregate['scheduled_ms_total'] = min(1e12, aggregate['scheduled_ms_total'] + scheduled_ms)
    aggregate['duration_ms_max'] = max(aggregate['duration_ms_max'], elapsed)
    aggregate['saturated'] = (aggregate['events'] >= _LIMIT or aggregate['items'] >= _LIMIT or aggregate['duration_ms_total'] >= 1e12 or aggregate['scheduled_ms_total'] >= 1e12)
    if name == 'backoff' and trigger_outcome is not None:
        trigger = aggregate.setdefault('triggers', {}).setdefault(trigger_outcome, {'events': 0, 'duration_ms_total': 0.0, 'scheduled_ms_total': 0.0})
        trigger['events'] = min(_LIMIT, trigger['events'] + 1)
        trigger['duration_ms_total'] = min(1e12, trigger['duration_ms_total'] + elapsed)
        trigger['scheduled_ms_total'] = min(1e12, trigger['scheduled_ms_total'] + scheduled_ms)
        trigger['saturated'] = (trigger['events'] >= _LIMIT or trigger['duration_ms_total'] >= 1e12 or trigger['scheduled_ms_total'] >= 1e12)
    _recent.append(dict(phase=name, outcome=outcome, duration_ms=elapsed, count=count,
                        interrupted_phase=interrupted, scheduled_ms=scheduled_ms,
                        trigger_outcome=trigger_outcome, duration_kind=duration_kind))


@contextmanager
def phase(name):
    if name not in PHASES:
        raise ValueError('unknown completion diagnostic phase')
    started = time.monotonic()
    measurement = Measurement()
    trace = _trace.get()
    if trace is not None:
        trace['interrupted'] = None
        trace['exception'] = None
    try:
        yield measurement
    except BaseException as exc:
        trace = _trace.get()
        if trace is not None and trace['exception'] is not exc:
            trace['interrupted'] = name
            trace['exception'] = exc
        _record(name, _outcome(exc), started, measurement.count)
        raise
    else:
        _record(name, 'completed', started, measurement.count)


@contextmanager
def loop_trace():
    trace = {'interrupted': None, 'exception': None}
    token = _trace.set(trace)
    started = time.monotonic()
    try:
        yield
    except BaseException as exc:
        # asyncio.timeout translates the exact cancellation into TimeoutError.
        same_exception = trace['exception'] is exc or (
            isinstance(exc, TimeoutError) and isinstance(exc.__cause__, asyncio.CancelledError)
            and trace['exception'] is exc.__cause__
        )
        _record('loop', _outcome(exc), started,
                interrupted=trace['interrupted'] if same_exception else None)
        raise
    else:
        _record('loop', 'completed', started)
    finally:
        # Only a temporary task-local reference; never copied to metrics.
        trace['exception'] = None
        _trace.reset(token)


@asynccontextmanager
async def permit(context):
    started = time.monotonic()
    _record('permit', 'requested', started)
    acquired = False
    try:
        async with context:
            acquired = True
            _record('permit', 'acquired', started, duration_kind='wait')
            held = time.monotonic()
            yield
    except BaseException as exc:
        if not acquired:
            trace = _trace.get()
            if trace is not None:
                trace['interrupted'] = 'permit'
                trace['exception'] = exc
            _record('permit', _outcome(exc), started, duration_kind='wait')
        raise
    finally:
        if acquired:
            # Completed means the permit context ended, not business success.
            _record('permit', 'completed', held, duration_kind='hold')


async def observe(name, awaitable, *, result_count=False):
    with phase(name) as measurement:
        result = await awaitable
        measurement.count = len(result) if result_count else 1
        return result


def snapshot():
    return {'counters': deepcopy(_counters),
            'recent': [dict(record) for record in _recent]}


@contextmanager
def backoff(seconds, *, trigger_outcome):
    if trigger_outcome not in OUTCOMES:
        raise ValueError('unknown completion backoff trigger')
    started = time.monotonic()
    outcome = 'completed'
    try:
        yield
    except BaseException as exc:
        outcome = _outcome(exc)
        raise
    finally:
        _record('backoff', outcome, started, scheduled_ms=seconds * 1000,
                trigger_outcome=trigger_outcome)
