"""전용 프로세스: python -m app.morning_call_worker --role all|scheduler|delivery."""

import argparse
import asyncio
import logging
import signal
import time

from app.config import get_settings
from app.db.session import AsyncSessionLocal, engine
from app.services.common.db_work_budget import db_work_session
from app.services.member.push_send import _credentials
from app.services.morning_call.delivery import deliver_one
from app.services.morning_call.scheduler import schedule_due
from app.services.morning_call.transport import FCMSender

logger = logging.getLogger(__name__)


async def run(role):
    settings = get_settings()
    if role != "scheduler" and _credentials() is None:
        raise RuntimeError("morning call delivery requires FCM_CREDENTIALS_FILE")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    sender = FCMSender(settings)

    async def poll(name, step):
        heartbeat = 0.0
        while not stop.is_set():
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
            return count

    async def delivery_step():
        return await deliver_one(AsyncSessionLocal, settings, sender)

    try:
        async with asyncio.TaskGroup() as group:
            if role != "delivery":
                group.create_task(poll("scheduler", scheduler_step))
            if role != "scheduler":
                for _ in range(settings.morning_call_delivery_concurrency):
                    group.create_task(poll("delivery", delivery_step))
    finally:
        await sender.aclose()
        await engine.dispose()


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
