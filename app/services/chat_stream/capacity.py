import asyncio


class ChatStreamCapacityExceeded(RuntimeError):
    """The process-local active stream limit has been reached."""


class StreamLease:
    def __init__(self, capacity: "StreamCapacity"):
        self._capacity = capacity
        self._released = False
        self._close_lock = asyncio.Lock()

    async def aclose(self) -> None:
        async with self._close_lock:
            if self._released:
                return
            self._released = True
            await self._capacity._release()


class StreamCapacity:
    def __init__(self, limit: int):
        if limit <= 0:
            raise ValueError("limit must be greater than zero")
        self._limit = limit
        self._active = 0
        self._lock = asyncio.Lock()

    async def acquire(self) -> StreamLease:
        async with self._lock:
            if self._active >= self._limit:
                raise ChatStreamCapacityExceeded
            self._active += 1
        return StreamLease(self)

    async def _release(self) -> None:
        async with self._lock:
            if self._active <= 0:
                raise RuntimeError("stream capacity released below zero")
            self._active -= 1

    @property
    def active(self) -> int:
        return self._active
