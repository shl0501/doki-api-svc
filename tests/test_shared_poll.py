"""쉬는 일꾼 중 하나만 큐를 훑는다(dev 2026-12-02: 모닝콜 발송 일꾼 8개가 각자 1초마다)."""

import asyncio
from types import SimpleNamespace

from app import morning_call_worker as worker
from app.services.common.shared_poll import SharedPoll


async def _until(predicate, timeout=5.0):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0)


async def test_only_one_idle_waiter_holds_the_poll_and_hands_it_off():
    loop = asyncio.get_running_loop()
    shared = SharedPoll()
    seen = shared.revision
    waits = [asyncio.create_task(shared.wait(seen, timeout=0.5)) for _ in range(3)]
    await _until(lambda: shared.waiting == 3)
    assert shared.poller_present

    done, pending = await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
    first_at = loop.time()
    assert len(done) == 1 and done.pop().result() == seen
    assert len(pending) == 2, "더 많은 일꾼이 poll 을 쥐었다"
    assert shared.poller_present, "남은 일꾼에게 poll 을 넘기지 않았다"

    done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
    assert loop.time() - first_at >= 0.4, "넘겨받은 poll 이 일찍 울렸다"
    assert len(done) == 1 and len(pending) == 1

    shared.signal()
    assert await asyncio.wait_for(pending.pop(), 5) == seen + 1
    assert not shared.poller_present


async def test_a_signal_published_during_a_scan_is_not_lost():
    shared = SharedPoll()
    seen = shared.revision  # 훑기 전에 읽은 값
    shared.signal()  # 훑는 동안 온 신호
    assert await asyncio.wait_for(shared.wait(seen, timeout=60), 1) == seen + 1


async def test_a_cancelled_poller_hands_the_poll_to_a_remaining_waiter():
    shared = SharedPoll()
    seen = shared.revision
    poller = asyncio.create_task(shared.wait(seen, timeout=60))
    await _until(lambda: shared.waiting == 1)
    other = asyncio.create_task(shared.wait(seen, timeout=0.05))
    await _until(lambda: shared.waiting == 2)
    poller.cancel()
    assert await asyncio.wait_for(other, 5) == seen


def _worker_run(monkeypatch, *, scheduled):
    """모닝콜 워커를 가짜 단계로 돌린다. 발송 단계가 몇 번 훑었는지 센다."""
    scans = SimpleNamespace(delivery=0, scheduler=0)

    async def deliver_one(factory, settings, sender):
        scans.delivery += 1
        return False

    class _Db:
        async def commit(self):
            pass

    class _Session:
        async def __aenter__(self):
            return _Db()

        async def __aexit__(self, *exc):
            return False

    async def schedule_due(db, settings):
        scans.scheduler += 1
        return scheduled.pop(0) if scheduled else 0

    monkeypatch.setattr(worker, "deliver_one", deliver_one)
    monkeypatch.setattr(worker, "schedule_due", schedule_due)
    monkeypatch.setattr(worker, "db_work_session", lambda role, factory: _Session())
    monkeypatch.setattr(worker, "FCMSender", lambda settings, fcm: object())
    settings = SimpleNamespace(morning_call_poll_seconds=0.05, morning_call_delivery_concurrency=8)
    clients = SimpleNamespace(fcm=object())
    return scans, settings, clients


async def test_eight_idle_delivery_workers_scan_about_once_per_poll(monkeypatch):
    scans, settings, clients = _worker_run(monkeypatch, scheduled=[])
    task = asyncio.create_task(worker._run("delivery", settings, clients))
    try:
        await _until(lambda: scans.delivery >= 8)
        start = scans.delivery
        await asyncio.sleep(1.0)
        made = scans.delivery - start
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    # poll 하나가 0.05초마다면 1초에 약 20번, 일꾼 8개가 각자면 160번.
    assert made <= 40, made


async def test_scheduling_new_occurrences_wakes_every_delivery_worker(monkeypatch):
    """예약이 회차를 만들면 poll 을 기다리지 않고 발송 일꾼 모두가 훑는다."""
    go = asyncio.Event()
    scans, settings, clients = _worker_run(monkeypatch, scheduled=[])
    settings.morning_call_poll_seconds = 60  # poll 로는 설명되지 않게

    async def schedule_due(db, settings):
        scans.scheduler += 1
        await go.wait()
        return 3 if scans.scheduler == 1 else 0

    monkeypatch.setattr(worker, "schedule_due", schedule_due)
    task = asyncio.create_task(worker._run("all", settings, clients))
    try:
        await _until(lambda: scans.delivery >= 8 and scans.scheduler == 1)
        await asyncio.sleep(0.1)
        assert scans.delivery == 8, "쉬는 일꾼이 poll 없이 다시 훑었다"
        go.set()
        await _until(lambda: scans.delivery >= 16)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
