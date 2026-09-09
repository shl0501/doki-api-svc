import asyncio
import time
from collections import deque
from dataclasses import dataclass

from app.services.chat_stream.relay_observer import RelayBudget, RelayLimits, RelayObserver


class ChatStreamCapacityExceeded(RuntimeError):
    """The process-local request or binding-wait limit has been reached."""


@dataclass(frozen=True, slots=True)
class StreamCapacityEvent:
    phase: str
    request_owners: int
    binding_waiters: int
    active_streams: int
    duration_ms: float
    outcome: str
    reason: str | None


class StreamLease:
    def __init__(self, capacity: "StreamCapacity", *, started: float):
        self._capacity = capacity
        self._started = started
        self._released = False

    def relay_observer(self) -> RelayObserver | None:
        if self._capacity._relay_limits is None:
            return None
        return RelayObserver(self._capacity._relay_limits, self._capacity._relay_budget)

    async def aclose(self) -> None:
        await self._capacity._release_stream(self)


class RequestLease:
    def __init__(self, capacity: "StreamCapacity"):
        self._capacity = capacity
        self._started = time.monotonic()
        self._binding_started: float | None = None
        self._phase = "request"

    async def enter_binding_wait(self) -> None:
        await self._capacity._enter_binding_wait(self)

    async def promote_to_stream(self) -> StreamLease:
        return await self._capacity._promote(self)

    async def aclose(self) -> None:
        await self._capacity._release_request(self)


class StreamCapacity:
    def __init__(
        self, limit: int, binding_wait_limit: int | None = None, *,
        relay_limits: RelayLimits | None = None,
        relay_process_max_bytes: int = 8_388_608,
    ):
        self._relay_limits = relay_limits
        self._relay_budget = RelayBudget(relay_process_max_bytes)
        if limit <= 0:
            raise ValueError("limit must be greater than zero")
        if binding_wait_limit is None:
            binding_wait_limit = min(32, limit)
        if binding_wait_limit <= 0:
            raise ValueError("binding_wait_limit must be greater than zero")
        if binding_wait_limit > limit:
            raise ValueError("binding_wait_limit must not exceed limit")
        self._limit = limit
        self._binding_wait_limit = binding_wait_limit
        self._request_owners = 0
        self._binding_waiters = 0
        self._active_streams = 0
        self._lock = asyncio.Lock()
        self.events: deque[StreamCapacityEvent] = deque(maxlen=512)

    async def acquire_request(self) -> RequestLease:
        async with self._lock:
            if self._request_owners >= self._limit:
                self._record(
                    "preparation",
                    time.monotonic(),
                    "rejected",
                    "request_owner_capacity_full",
                )
                raise ChatStreamCapacityExceeded
            self._request_owners += 1
        return RequestLease(self)

    async def acquire(self) -> StreamLease:
        """Backward-compatible direct stream acquisition."""
        request = await self.acquire_request()
        return await request.promote_to_stream()

    async def _enter_binding_wait(self, lease: RequestLease) -> None:
        async with self._lock:
            if lease._phase == "binding":
                return
            if lease._phase != "request":
                raise RuntimeError("request lease cannot enter binding wait")
            if self._binding_waiters >= self._binding_wait_limit:
                self._record(
                    "binding",
                    lease._started,
                    "rejected",
                    "binding_wait_capacity_full",
                )
                raise ChatStreamCapacityExceeded
            self._binding_waiters += 1
            lease._binding_started = time.monotonic()
            lease._phase = "binding"

    async def _promote(self, lease: RequestLease) -> StreamLease:
        async with self._lock:
            if lease._phase not in {"request", "binding"}:
                raise RuntimeError("request lease cannot be promoted")
            binding_started = lease._binding_started
            if lease._phase == "binding":
                if self._binding_waiters <= 0:
                    raise RuntimeError("binding capacity released below zero")
                self._binding_waiters -= 1
            self._active_streams += 1
            lease._phase = "transferred"
            promoted_at = time.monotonic()
            self._record("preparation", lease._started, "promoted", None)
            if binding_started is not None:
                self._record("binding", binding_started, "promoted", None)
            return StreamLease(self, started=promoted_at)

    async def _release_request(self, lease: RequestLease) -> None:
        async with self._lock:
            if lease._phase in {"released", "transferred"}:
                return
            binding_started = lease._binding_started
            if lease._phase == "binding":
                if self._binding_waiters <= 0:
                    raise RuntimeError("binding capacity released below zero")
                self._binding_waiters -= 1
            if self._request_owners <= 0:
                raise RuntimeError("request capacity released below zero")
            self._request_owners -= 1
            lease._phase = "released"
            reason = (
                "binding_owner_released"
                if binding_started is not None
                else "preparation_owner_released"
            )
            self._record("preparation", lease._started, "released", reason)
            if binding_started is not None:
                self._record("binding", binding_started, "released", reason)

    async def _release_stream(self, lease: StreamLease) -> None:
        async with self._lock:
            if lease._released:
                return
            if self._active_streams <= 0 or self._request_owners <= 0:
                raise RuntimeError("stream capacity released below zero")
            self._active_streams -= 1
            self._request_owners -= 1
            lease._released = True
            self._record(
                "stream", lease._started, "released", "stream_owner_released"
            )

    def _record(
        self,
        phase: str,
        started: float,
        outcome: str,
        reason: str | None,
    ) -> None:
        self.events.append(
            StreamCapacityEvent(
                phase=phase,
                request_owners=self._request_owners,
                binding_waiters=self._binding_waiters,
                active_streams=self._active_streams,
                duration_ms=max(0.0, (time.monotonic() - started) * 1000),
                outcome=outcome,
                reason=reason,
            )
        )

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def active(self) -> int:
        return self._active_streams

    @property
    def active_streams(self) -> int:
        return self._active_streams

    @property
    def binding_waiters(self) -> int:
        return self._binding_waiters

    @property
    def request_owners(self) -> int:
        return self._request_owners
