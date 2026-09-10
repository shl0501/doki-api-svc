"""Process-shared finite I/O lanes; no response data is cached here."""
from __future__ import annotations

import asyncio
import math
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar


class CapacityExceeded(RuntimeError):
    pass


class BoundedBudget:
    def __init__(self, limit: int, *, max_waiters: int, wait_seconds: float):
        if limit < 1 or max_waiters < 0 or wait_seconds <= 0 or not math.isfinite(wait_seconds):
            raise ValueError("capacity requires positive limit/time and nonnegative waiters")
        self.limit = limit
        self.max_waiters = max_waiters
        self.wait_seconds = wait_seconds
        self.active = 0
        self.waiting = 0
        self._semaphore = asyncio.Semaphore(limit)

    @asynccontextmanager
    async def permit(self):
        waiting = self._semaphore.locked()
        if waiting and self.waiting >= self.max_waiters:
            raise CapacityExceeded("capacity queue full")
        if waiting:
            self.waiting += 1
        try:
            try:
                async with asyncio.timeout(self.wait_seconds):
                    await self._semaphore.acquire()
            except TimeoutError as exc:
                raise CapacityExceeded("capacity wait expired") from exc
        finally:
            if waiting:
                self.waiting -= 1
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1
            self._semaphore.release()


_lane: ContextVar[str] = ContextVar("finite_io_lane", default="short")
_held: ContextVar[tuple[object, str, asyncio.Task | None] | None] = ContextVar("finite_io_held", default=None)


@contextmanager
def capacity_scope(lane: str):
    token = _lane.set(lane)
    try:
        yield
    finally:
        _lane.reset(token)


class CapacityBudgets:
    def __init__(self, *, short=8, history=8, finalization=4, max_waiters=32, wait_seconds=0.25):
        self.lanes = {
            name: BoundedBudget(size, max_waiters=max_waiters, wait_seconds=wait_seconds)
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
    async def permit(self, *, lookup=False):
        lane = _lane.get()
        if lookup and lane != "finalization":
            lane = "history"
        owner = (self, lane, asyncio.current_task())
        if _held.get() == owner:
            yield
            return
        async with self.lanes[lane].permit():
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
