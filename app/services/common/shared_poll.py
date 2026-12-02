"""같은 큐를 보는 여러 일꾼이 쉬는 동안 큐를 훑는 일을 하나만 맡게 하는 깨우기 장치.

일꾼 수는 동시에 처리할 수 있는 일의 수다. 쉬는 동안 큐를 훑는 빈도의 이유가 아니다.
일꾼마다 자기 timeout 으로 기다리면 빈 큐를 일꾼 수만큼 훑는다(dev 2026-12-02: 모닝콜 발송
일꾼 8개가 1초마다 각자 잠금 조회 — 대수당 초당 8건).

- 쉬는 일꾼 중 하나만 poll timeout 을 쥔다. 나머지는 신호만 기다린다.
- poll 을 쥔 일꾼이 떠나면(poll 이 울렸거나, 신호가 왔거나, 취소됐거나) 남은 일꾼 하나에게 그
  자리에서 넘긴다. revision 은 움직이지 않으므로 넘겨받은 쪽은 훑지 않고 timeout 만 새로 잡는다.
- 같은 프로세스에서 일이 생기면 `signal()` 로 모두 깨운다.
- 일꾼은 훑기 전에 `revision` 을 읽고, 훑은 뒤 그 값으로 `wait` 한다. 훑는 동안 온 신호는
  revision 이 이미 달라져 있으므로 잃지 않는다.

chat-svc `_LifecycleWake` 와 같은 규칙이다.
"""

from __future__ import annotations

import asyncio


class SharedPoll:
    def __init__(self) -> None:
        self._revision = 0
        self._waiters: set[asyncio.Event] = set()
        self._poller_present = False

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def waiting(self) -> int:
        return len(self._waiters)

    @property
    def poller_present(self) -> bool:
        return self._poller_present

    def signal(self) -> None:
        self._revision += 1
        for waiter in self._waiters:
            waiter.set()

    async def wait(self, seen: int, *, timeout: float | None) -> int:
        """`seen` 뒤로 신호가 오거나, 이 일꾼이 쥔 poll 이 울릴 때까지 기다린다."""
        if self._revision != seen:
            return self._revision
        waiter = asyncio.Event()
        self._waiters.add(waiter)
        try:
            while self._revision == seen:
                poller = timeout is not None and not self._poller_present
                if poller:
                    self._poller_present = True
                try:
                    async with asyncio.timeout(timeout if poller else None):
                        await waiter.wait()
                except TimeoutError:
                    break
                finally:
                    if poller:
                        self._poller_present = False
                        self._hand_off(waiter)
                # 새 revision 없이 깨어났다 — poll 을 넘겨받았다.
                waiter.clear()
        finally:
            self._waiters.discard(waiter)
        return self._revision

    def _hand_off(self, leaving: asyncio.Event) -> None:
        for waiter in self._waiters:
            if waiter is not leaving:
                waiter.set()
                return
