"""Finite transport observers; generation ownership remains in chat-svc.

All accounting is local to one event loop. Retained bytes/count include the frame
currently being sent, so moving it from the queue cannot bypass a memory limit.
The upstream parser separately bounds its one transient decoded frame.
"""
import asyncio
import math
import logging
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

import anyio

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RelayLimits:
    max_frames: int = 32
    max_bytes: int = 65_536
    max_age_seconds: float = 10.0
    send_timeout_seconds: float = 5.0

    def __post_init__(self):
        if any(not math.isfinite(value) or value <= 0 for value in (
            self.max_frames, self.max_bytes, self.max_age_seconds,
            self.send_timeout_seconds,
        )):
            raise ValueError('relay limits must be finite and positive')


class RelayBudget:
    def __init__(self, max_bytes: int = 8_388_608):
        if max_bytes <= 0:
            raise ValueError('relay byte budget must be positive')
        self.max_bytes = max_bytes
        self.retained_bytes = 0

    def reserve(self, size: int) -> bool:
        if self.retained_bytes + size > self.max_bytes:
            return False
        self.retained_bytes += size
        return True

    def release(self, size: int) -> None:
        self.retained_bytes -= size


class _Detached(Exception):
    pass


class RelayObserver:
    def __init__(self, limits: RelayLimits, budget: RelayBudget):
        self.limits = limits
        self.budget = budget
        self.reason: str | None = None
        self._tasks: tuple[asyncio.Task, ...] = ()
        self._started = False
        self._finished = asyncio.Event()

    async def close(self, reason: str) -> None:
        """Detach only this observer and wait for its owned tasks to finish."""
        self.reason = self.reason or reason
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._started:
            await self._finished.wait()

    async def run(
        self,
        upstream: AsyncIterator[bytes],
        downstream: Callable[[bytes], Awaitable[None]],
    ) -> str:
        if self._started:
            raise RuntimeError('relay observer is single-use')
        self._started = True
        queue: deque[tuple[bytes, float]] = deque()
        changed = asyncio.Event()
        retained = 0
        eof = False
        loop = asyncio.get_running_loop()

        async def pump():
            nonlocal retained, eof
            async for frame in upstream:
                if len(queue) >= self.limits.max_frames:
                    raise _Detached('frame_capacity')
                if retained + len(frame) > self.limits.max_bytes:
                    raise _Detached('byte_capacity')
                if not self.budget.reserve(len(frame)):
                    raise _Detached('process_byte_capacity')
                retained += len(frame)
                queue.append((frame, loop.time()))
                del frame
                changed.set()
                # An immediately-ready source must not starve the socket writer.
                await asyncio.sleep(0)
            eof = True
            changed.set()

        async def writer():
            nonlocal retained
            while True:
                if not queue:
                    if eof:
                        return
                    changed.clear()
                    await changed.wait()
                    continue
                frame, enqueued = queue[0]
                age_remaining = enqueued + self.limits.max_age_seconds - loop.time()
                if age_remaining <= 0:
                    raise _Detached('frame_age')
                deadline = min(age_remaining, self.limits.send_timeout_seconds)
                try:
                    async with asyncio.timeout(deadline):
                        await downstream(frame)
                except TimeoutError:
                    reason = ('frame_age' if age_remaining <= self.limits.send_timeout_seconds
                              else 'send_timeout')
                    raise _Detached(reason) from None
                queue.popleft()
                retained -= len(frame)
                self.budget.release(len(frame))
                del frame

        self._tasks = (
            asyncio.create_task(pump(), name='relay-pump'),
            asyncio.create_task(writer(), name='relay-writer'),
        )
        try:
            await asyncio.gather(*self._tasks)
            self.reason = self.reason or 'eof'
        except _Detached as exc:
            self.reason = str(exc)
        except asyncio.CancelledError:
            if self.reason is None:
                self.reason = 'cancelled'
                raise
        except BaseException:
            self.reason = self.reason or "transport_error"
            raise
        finally:
            # Starlette's disconnect cancellation is a level-triggered AnyIO
            # scope. Shield cleanup so it cannot interrupt our task drain.
            with anyio.CancelScope(shield=True):
                for task in self._tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*self._tasks, return_exceptions=True)
                self._tasks = ()
                queue.clear()
                self.budget.release(retained)
                closer = getattr(upstream, 'aclose', None)
                try:
                    if closer is not None:
                        await closer()
                finally:
                    self._finished.set()
                    logger.info("chat relay detached", extra={"relay_reason": self.reason})
        return self.reason
