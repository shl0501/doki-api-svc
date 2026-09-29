"""Bounded process-local receipt timings; never stores identities or payloads."""
import asyncio
import time
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from app.services.common.worker_timing import LOOP_BATCH_LIMIT
from app.services.common.capacity import CapacityExceeded

PHASES = frozenset({'loop', 'permit', 'ack_batch', 'ack', 'enrollment', 'claim', 'apply', 'resolve', 'release'})
OUTCOMES = frozenset({'requested', 'acquired', 'completed', 'error', 'timeout', 'cancelled', 'rejected'})
_LIMIT = 1_000_000
_recent = deque(maxlen=64)
_counters = {}
_trace = ContextVar('receipt_phase_trace', default=None)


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


def _record(name, outcome, started, count=0, interrupted=None):
    elapsed = min(86_400_000.0, max(0.0, (time.monotonic() - started) * 1000))
    key = name + '.' + outcome
    aggregate = _counters.setdefault(key, {'events': 0, 'items': 0, 'duration_ms_total': 0.0, 'duration_ms_max': 0.0})
    count = min(LOOP_BATCH_LIMIT, max(0, count))
    aggregate['events'] = min(_LIMIT, aggregate['events'] + 1)
    aggregate['items'] = min(_LIMIT, aggregate['items'] + count)
    aggregate['duration_ms_total'] = min(1e12, aggregate['duration_ms_total'] + elapsed)
    aggregate['duration_ms_max'] = max(aggregate['duration_ms_max'], elapsed)
    _recent.append(dict(phase=name, outcome=outcome, duration_ms=elapsed, count=count,
                        interrupted_phase=interrupted))


@contextmanager
def phase(name):
    if name not in PHASES:
        raise ValueError('unknown receipt diagnostic phase')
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
            _record('permit', 'acquired', started)
            yield
    except BaseException as exc:
        if not acquired:
            trace = _trace.get()
            if trace is not None:
                trace['interrupted'] = 'permit'
                trace['exception'] = exc
            _record('permit', _outcome(exc), started)
        raise


async def observe(name, awaitable, *, result_count=False):
    with phase(name) as measurement:
        result = await awaitable
        measurement.count = len(result) if result_count else 1
        return result


def snapshot():
    return {'counters': {key: dict(value) for key, value in _counters.items()},
            'recent': [dict(record) for record in _recent]}
