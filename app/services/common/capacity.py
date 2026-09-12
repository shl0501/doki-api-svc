"""Process-shared finite I/O lanes; no response data is cached here."""
from __future__ import annotations

import asyncio
import math
import time
from collections import Counter, deque
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from app.services.common.capacity_types import LifecyclePurpose


class CapacityExceeded(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class CapacityEvent:
    lane: str
    purpose: LifecyclePurpose | None
    active: int
    waiting: int
    wait_ms: float
    outcome: str
    reason: str | None


class BoundedBudget:
    def __init__(
        self,
        limit: int,
        *,
        max_waiters: int | None,
        wait_seconds: float | None,
        name: str = "unnamed",
    ):
        if (
            limit < 1
            or (max_waiters is not None and (type(max_waiters) is not int or max_waiters < 0))
            or (wait_seconds is not None and (wait_seconds <= 0 or not math.isfinite(wait_seconds)))
        ):
            raise ValueError("capacity requires positive limit/time and nonnegative waiters")
        self.limit = limit
        self.max_waiters = max_waiters
        self.wait_seconds = wait_seconds
        self.name = name
        self.acquisitions = 0
        self.wait_count = 0
        self.wait_ms_total = 0.0
        self.wait_ms_max = 0.0
        self.rejections: Counter[str] = Counter()
        self.active = 0
        self.waiting = 0
        self.events: deque[CapacityEvent] = deque(maxlen=512)
        self._semaphore = asyncio.Semaphore(limit)

    def permit(self, *, purpose: LifecyclePurpose | None = None):
        return self._permit(self._semaphore, purpose=purpose)

    def receipt_permit(self, *, purpose: LifecyclePurpose | None = None):
        # Default OFF uses exactly the same pool as every other owner.
        return self.permit(purpose=purpose)

    def _change(self, field, delta, partition):
        setattr(self, field, getattr(self, field) + delta)
        if partition is not None:
            partition[field] += delta

    @asynccontextmanager
    async def _permit(self, semaphore, *, purpose=None, partition=None):
        started = time.monotonic()
        waiting = semaphore.locked()
        if waiting and self.max_waiters is not None and self.waiting >= self.max_waiters:
            self._record(started, purpose, "rejected", "capacity_queue_full")
            raise CapacityExceeded("capacity queue full")
        if waiting:
            self._change('waiting', 1, partition)
        wait_outcome: tuple[str, str] | None = None
        try:
            try:
                async with asyncio.timeout(self.wait_seconds):
                    await semaphore.acquire()
            except asyncio.CancelledError:
                wait_outcome = ("cancelled", "capacity_wait_cancelled")
                raise
            except TimeoutError as exc:
                wait_outcome = ("rejected", "capacity_wait_expired")
                raise CapacityExceeded("capacity wait expired") from exc
        finally:
            if waiting:
                self._change('waiting', -1, partition)
            if wait_outcome is not None:
                self._record(started, purpose, *wait_outcome)
        wait_ms = max(0.0, (time.monotonic() - started) * 1000)
        self.acquisitions += 1
        self._record_wait(wait_ms)
        self._change('active', 1, partition)
        try:
            try:
                yield
            except asyncio.CancelledError:
                self._change('active', -1, partition)
                semaphore.release()
                self._record(started, purpose, "cancelled", "capacity_owner_cancelled", wait_ms=wait_ms)
                raise
            except BaseException:
                self._change('active', -1, partition)
                semaphore.release()
                self._record(started, purpose, "error", "capacity_owner_error", wait_ms=wait_ms)
                raise
            else:
                self._change('active', -1, partition)
                semaphore.release()
                self._record(started, purpose, "completed", None, wait_ms=wait_ms)
        finally:
            pass

    def _record_wait(self, wait_ms: float) -> None:
        self.wait_count += 1
        self.wait_ms_total += wait_ms
        self.wait_ms_max = max(self.wait_ms_max, wait_ms)

    def snapshot(self) -> dict:
        return {
            "active": self.active, "waiting": self.waiting,
            "limit": self.limit, "max_waiters": self.max_waiters,
            "acquisitions": self.acquisitions, "wait_count": self.wait_count,
            "wait_ms_total": self.wait_ms_total, "wait_ms_max": self.wait_ms_max,
            "rejections": dict(self.rejections),
        }

    def _record(
        self,
        started: float,
        purpose: LifecyclePurpose | None,
        outcome: str,
        reason: str | None,
        *,
        wait_ms: float | None = None,
    ) -> None:
        elapsed = max(0.0, (time.monotonic() - started) * 1000) if wait_ms is None else wait_ms
        if wait_ms is None:
            self._record_wait(elapsed)
        if outcome == "rejected" and reason is not None:
            self.rejections[reason] += 1
        self.events.append(
            CapacityEvent(
                lane=self.name,
                purpose=purpose,
                active=self.active,
                waiting=self.waiting,
                wait_ms=elapsed,
                outcome=outcome,
                reason=reason,
            )
        )


class ReceiptReservedBudget(BoundedBudget):
    """One non-borrowable receipt slot within the same aggregate budget."""

    def __init__(self, limit, **kwargs):
        if limit < 2:
            raise ValueError("receipt reservation requires at least 2 slots")
        super().__init__(limit, **kwargs)
        self._semaphore = asyncio.Semaphore(limit - 1)
        self._receipt_semaphore = asyncio.Semaphore(1)
        self._partitions = {
            'normal': {'limit': limit - 1, 'active': 0, 'waiting': 0},
            'receipt': {'limit': 1, 'active': 0, 'waiting': 0},
        }

    def permit(self, *, purpose: LifecyclePurpose | None = None):
        return self._permit(self._semaphore, purpose=purpose,
                            partition=self._partitions['normal'])

    def receipt_permit(self, *, purpose: LifecyclePurpose | None = None):
        return self._permit(self._receipt_semaphore, purpose=purpose,
                            partition=self._partitions['receipt'])

    def snapshot(self):
        return super().snapshot() | {
            'partitions': {name: dict(values) for name, values in self._partitions.items()}
        }


_lane: ContextVar[str] = ContextVar("finite_io_lane", default="short")
_purpose: ContextVar[LifecyclePurpose | None] = ContextVar(
    "finite_io_purpose", default=None
)
_held: ContextVar[tuple[object, str, asyncio.Task | None] | None] = ContextVar("finite_io_held", default=None)


def current_capacity_purpose() -> LifecyclePurpose | None:
    return _purpose.get()


@contextmanager
def capacity_scope(lane: str, *, purpose: LifecyclePurpose | None = None):
    token = _lane.set(lane)
    purpose_token = _purpose.set(purpose)
    try:
        yield
    finally:
        _purpose.reset(purpose_token)
        _lane.reset(token)


class CapacityBudgets:
    def __init__(self, *, short=8, history=8, finalization=4, max_waiters=None, wait_seconds=None):
        self.lanes = {
            name: BoundedBudget(
                size,
                max_waiters=max_waiters,
                wait_seconds=wait_seconds,
                name=name,
            )
            for name, size in (("short", short), ("history", history), ("finalization", finalization))
        }

    @classmethod
    def from_settings(cls, settings):
        return cls(short=settings.chat_rest_short_concurrency,
                   history=settings.chat_history_lookup_concurrency,
                   finalization=settings.chat_finalization_http_concurrency,
                   max_waiters=settings.chat_rest_max_waiters,
                   wait_seconds=settings.chat_rest_wait_seconds)

    @asynccontextmanager
    async def permit(
        self,
        *,
        lookup=False,
        purpose: LifecyclePurpose | None = None,
    ):
        lane = _lane.get()
        purpose = purpose if purpose is not None else _purpose.get()
        if lookup and lane != "finalization":
            lane = "history"
        owner = (self, lane, asyncio.current_task())
        if _held.get() == owner:
            yield
            return
        async with self.lanes[lane].permit(purpose=purpose):
            token = _held.set(owner)
            scope = _lane.set(lane)
            try:
                yield
            finally:
                _lane.reset(scope)
                _held.reset(token)


_budgets: CapacityBudgets | None = None
_budget_loop = None


def install_budgets(budgets: CapacityBudgets | None):
    global _budgets, _budget_loop
    _budgets = budgets
    _budget_loop = asyncio.get_running_loop() if budgets is not None else None


def get_budgets() -> CapacityBudgets:
    global _budgets, _budget_loop
    loop = asyncio.get_running_loop()
    if _budgets is None or _budget_loop is not loop:
        from app.config import get_settings
        _budgets = CapacityBudgets.from_settings(get_settings())
        _budget_loop = loop
    return _budgets
