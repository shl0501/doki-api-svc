"""Fixed-cardinality, payload-free reasons for completion deferral."""
from contextvars import ContextVar
from dataclasses import dataclass

REASONS = frozenset({"unfinished_reference", "control_missing", "control_nonterminal",
    "admission_open", "cursor_gap", "local_due_future", "generation_pending"})
_counts = {reason: 0 for reason in sorted(REASONS)}


@dataclass(slots=True)
class ReadinessTrace:
    reason: str | None = None


_trace = ContextVar("completion_readiness", default=None)


def start_trace():
    trace = ReadinessTrace()
    return trace, _trace.set(trace)


def finish_trace(token):
    _trace.reset(token)


def record_readiness(reason):
    if reason is not None and reason not in REASONS:
        raise ValueError("unknown completion readiness reason")
    trace = _trace.get()
    if trace is not None:
        trace.reason = reason


def record_pending(reason):
    if reason in REASONS:
        _counts[reason] = min(1_000_000, _counts[reason] + 1)


def snapshot():
    return dict(_counts)
