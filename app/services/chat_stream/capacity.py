import asyncio
import time
from collections import Counter, deque
from contextlib import contextmanager
from dataclasses import dataclass

from app.services.common import command_stages
from app.errors import ReasonedError
from app.services.common.retry_after import RETRY_AFTER_SECONDS
from app.services.chat_stream.relay_observer import RelayBudget, RelayLimits, RelayObserver


class ChatStreamCapacityExceeded(ReasonedError, RuntimeError):
    """The process-local request or binding-wait limit has been reached.

    503 `{code, retryable: true}` + `Retry-After`.
    """

    status_code = 503
    code = "CHAT_STREAM_CAPACITY_EXCEEDED"
    detail_form = "object"
    fixed_extra = {"retryable": True}
    fixed_headers = {"Retry-After": RETRY_AFTER_SECONDS}


@dataclass(frozen=True, slots=True)
class StreamCapacityEvent:
    phase: str
    request_owners: int
    binding_waiters: int
    active_streams: int
    preparing_requests: int
    duration_ms: float
    outcome: str
    reason: str | None


class StreamLease:
    def __init__(self, capacity: "StreamCapacity", *, started: float):
        self._capacity = capacity
        self._started = started
        self._released = False
        self._stream_started_ns = time.monotonic_ns()

    @contextmanager
    def upstream_segment(self):
        """Measure the remote open that this request owner is held across.

        Waiting for upstream headers is network time, not database occupancy, so
        it is its own segment of the owner's lifetime. The stream segment starts
        where this one ends, so the five segments partition the owner's lifetime
        instead of nesting inside one another.
        """
        started_ns = time.monotonic_ns()
        outcome = "ok"
        try:
            yield
        except BaseException as exc:
            outcome = command_stages._outcome(exc)
            raise
        finally:
            ended_ns = time.monotonic_ns()
            self._stream_started_ns = ended_ns
            command_stages.emit_nested(
                "request_owner", parent_phase=None, segment="upstream",
                started_ns=started_ns, ended_ns=ended_ns, outcome=outcome,
            )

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
        self._started_ns = time.monotonic_ns()
        self._binding_started_ns: int | None = None

    async def enter_binding_wait(self) -> None:
        await self._capacity._enter_binding_wait(self)

    async def promote_to_stream(self) -> StreamLease:
        return await self._capacity._promote(self)

    async def aclose(self) -> None:
        await self._capacity._release_request(self)


class StreamCapacity:
    def __init__(
        self, limit: int, *,
        relay_limits: RelayLimits | None = None,
        preparing_limit: int | None = None,
        stream_limit: int | None = None,
        relay_process_max_bytes: int = 8_388_608,
    ):
        self._relay_limits = relay_limits
        self._relay_budget = RelayBudget(relay_process_max_bytes)
        if limit <= 0:
            raise ValueError("limit must be greater than zero")
        preparing_limit = limit if preparing_limit is None else preparing_limit
        stream_limit = limit if stream_limit is None else stream_limit
        if any(type(value) is not int or not 1 <= value <= limit for value in (preparing_limit, stream_limit)):
            raise ValueError("phase limits must be positive integers within aggregate limit")
        self._preparing_limit = preparing_limit
        self._stream_limit = stream_limit
        self.rejections: Counter[str] = Counter()
        self._limit = limit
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
            if self.preparing_requests >= self._preparing_limit:
                self._record("preparation", time.monotonic(), "rejected", "preparation_capacity_full")
                raise ChatStreamCapacityExceeded
            self._request_owners += 1
        return RequestLease(self)

    async def acquire(self) -> StreamLease:
        """Backward-compatible direct stream acquisition."""
        request = await self.acquire_request()
        try:
            return await request.promote_to_stream()
        except BaseException:
            await request.aclose()
            raise

    async def _enter_binding_wait(self, lease: RequestLease) -> None:
        async with self._lock:
            if lease._phase == "binding":
                return
            if lease._phase != "request":
                raise RuntimeError("request lease cannot enter binding wait")
            self._binding_waiters += 1
            lease._binding_started = time.monotonic()
            lease._binding_started_ns = time.monotonic_ns()
            lease._phase = "binding"

    async def _promote(self, lease: RequestLease) -> StreamLease:
        async with self._lock:
            if lease._phase not in {"request", "binding"}:
                raise RuntimeError("request lease cannot be promoted")
            if self._active_streams >= self._stream_limit:
                self._record("stream", lease._started, "rejected", "stream_capacity_full")
                raise ChatStreamCapacityExceeded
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
            self._record_segments(lease, outcome="ok", reason="promoted_to_stream")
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
            # The owner gave up its lifetime without ever producing a stream, so
            # the segments it did occupy are not recorded as a clean run.
            self._record_segments(lease, outcome="cancelled", reason=reason)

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
            ended_ns = time.monotonic_ns()
            command_stages.emit_nested(
                "request_owner", parent_phase=None, segment="stream",
                started_ns=lease._stream_started_ns, ended_ns=ended_ns,
            )
            # Request ownership and the stream are released in the same critical
            # section today, so cleanup is measured here rather than assumed to be
            # zero. A later change that separates them will show up as a real one.
            command_stages.emit_nested(
                "request_owner", parent_phase=None, segment="cleanup",
                started_ns=ended_ns, ended_ns=time.monotonic_ns(),
            )

    def _record_segments(self, lease: "RequestLease", *, outcome: str, reason: str) -> None:
        """Publish this owner's preparation and binding segments as nested spans.

        Preparation ends where binding wait begins, so the two never overlap and a
        reducer may add them. Neither is summed into the phase that owns them.

        The binding segment also names why this owner waited, because a wait on an
        earlier run's end barrier and a wait for this call's own session bind are
        different problems with different owners.

        The reason is the stage that held the owner longest and `reason_ms` carries
        the whole measured split, so a reader never has to infer a cause from one
        instant. Reasons that were never measured are absent rather than zero, and
        their total may be shorter than the segment when part of the wait was not
        attributable to any of them.

        The total can also exceed the segment. An expired lease lets two attempts
        on one call publish overlapping stages, and the overlap is credited to
        both reasons while the leftover is clamped away. Read the split as an
        attribution of this segment, not as an exact partition of it.
        """
        ended_ns = time.monotonic_ns()
        preparation_end = (
            lease._binding_started_ns if lease._binding_started_ns is not None else ended_ns
        )
        command_stages.emit_nested(
            "request_owner", parent_phase=None, segment="preparation",
            started_ns=lease._started_ns, ended_ns=preparation_end, outcome=outcome,
            reason=reason,
        )
        if lease._binding_started_ns is not None:
            command_stages.emit_nested(
                "request_owner", parent_phase=None, segment="binding",
                started_ns=lease._binding_started_ns, ended_ns=ended_ns, outcome=outcome,
                reason=command_stages.binding_reason(),
                reason_ms=command_stages.binding_breakdown(),
            )

    def _record(
        self,
        phase: str,
        started: float,
        outcome: str,
        reason: str | None,
    ) -> None:
        if outcome == "rejected" and reason is not None:
            self.rejections[reason] += 1
        if outcome == "rejected":
            # A rejection is an instantaneous decision that holds nothing, so it is
            # counted rather than turned into a zero length duration sample.
            # An unfamiliar phase goes to its own bucket instead of being relabelled
            # as preparation, which would silently inflate that segment's refusals.
            command_stages.rejection(
                segment=phase if phase in command_stages.REQUEST_OWNER_SEGMENTS else "unknown",
                reason=reason,
                phase=None,
            )
        self.events.append(
            StreamCapacityEvent(
                phase=phase,
                request_owners=self._request_owners,
                binding_waiters=self._binding_waiters,
                active_streams=self._active_streams,
                preparing_requests=self.preparing_requests,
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

    @property
    def preparing_requests(self) -> int:
        return self._request_owners - self._active_streams

    def snapshot(self):
        return {
            "request_owners": self.request_owners, "preparing_requests": self.preparing_requests,
            "preparing_without_binding": self.preparing_requests - self.binding_waiters,
            "binding_waiters": self.binding_waiters, "active_streams": self.active_streams,
            "relay_retained_bytes": self._relay_budget.retained_bytes,
            "limits": {"request_owners": self._limit, "preparing_requests": self._preparing_limit,
                       "active_streams": self._stream_limit,
                       "relay_bytes": self._relay_budget.max_bytes},
            "rejections": dict(self.rejections),
        }
