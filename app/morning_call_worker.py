"""전용 프로세스: python -m app.morning_call_worker --role all|scheduler|delivery."""

import argparse
import asyncio
import logging
import signal
import time

from app.clients import open_clients
from app.config import get_settings
from app.db.session import AsyncSessionLocal, engine
from app.services.common.db_work_budget import db_work_session
from app.services.common.shared_poll import SharedPoll
from app.services.morning_call.delivery import deliver_one
from app.services.morning_call.scheduler import schedule_due
from app.services.morning_call.transport import FCMSender

logger = logging.getLogger(__name__)


async def run(role):
    settings = get_settings()
    # 외부 클라이언트는 진입점이 만들어 넘긴다(ADR-0035 X3).
    try:
        async with open_clients(settings, chat_stream=False) as clients:
            await _run(role, settings, clients)
    finally:
        await engine.dispose()


async def _run(role, settings, clients):
    if role != "scheduler" and clients.fcm is None:
        raise RuntimeError("morning call delivery requires FCM credentials")
    stop = asyncio.Event()
    # 발송 일꾼들은 쉬는 동안 하나만 큐를 훑는다. 예약이 회차를 만들면 바로 모두 깨운다.
    delivery = SharedPoll()

    def request_stop():
        stop.set()
        delivery.signal()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, request_stop)
    sender = FCMSender(settings, clients.fcm)

    async def poll(name, step, shared=None):
        heartbeat = 0.0
        while not stop.is_set():
            # 훑기 전에 읽는다 — 훑는 동안 온 신호를 잃지 않는다.
            seen = shared.revision if shared is not None else None
            try:
                count = await step()
                if time.monotonic() - heartbeat >= 30:
                    logger.info("morning_call.heartbeat role=%s", name)
                    heartbeat = time.monotonic()
                if count:
                    await asyncio.sleep(0)
                    continue
            except Exception as exc:
                logger.error(
                    "morning_call.iteration_failed role=%s type=%s",
                    name,
                    type(exc).__name__,
                )
            if shared is not None:
                await shared.wait(seen, timeout=settings.morning_call_poll_seconds)
                continue
            try:
                await asyncio.wait_for(
                    stop.wait(), timeout=settings.morning_call_poll_seconds
                )
            except TimeoutError:
                pass

    async def scheduler_step():
        async with db_work_session("background", AsyncSessionLocal) as db:
            count = await schedule_due(db, settings)
            await db.commit()
            if count:
                logger.info("morning_call.scheduled count=%s", count)
        if count:
            delivery.signal()
        return count

    async def delivery_step():
        return await deliver_one(AsyncSessionLocal, settings, sender)

    async with asyncio.TaskGroup() as group:
        if role != "delivery":
            group.create_task(poll("scheduler", scheduler_step))
        if role != "scheduler":
            for _ in range(settings.morning_call_delivery_concurrency):
                group.create_task(poll("delivery", delivery_step, delivery))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--role", choices=("all", "scheduler", "delivery"), default="all"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    asyncio.run(run(args.role))


if __name__ == "__main__":
    main()
