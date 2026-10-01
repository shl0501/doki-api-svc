"""API와 모닝콜 워커를 별도 프로세스로 실행하고 함께 종료한다.

ECS의 기존 API task에서 사용한다. 어느 자식이든 종료하면 task 전체를 실패시켜
API만 살아 있고 발송기는 죽은 상태가 health check 뒤에 숨지 않게 한다.
"""

import asyncio
import logging
import os
import signal
import sys

logger = logging.getLogger(__name__)


async def supervise(commands, *, shutdown_seconds=20):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    processes = []
    watchers = []
    stopping = asyncio.create_task(stop.wait())
    try:
        for name, command, env in commands:
            child = await asyncio.create_subprocess_exec(*command, env=env)
            processes.append((name, child))
            watchers.append(asyncio.create_task(child.wait()))
        done, _ = await asyncio.wait(
            [stopping, *watchers], return_when=asyncio.FIRST_COMPLETED
        )
        if stopping in done:
            return 0
        for (name, child), watcher in zip(processes, watchers):
            if watcher in done:
                logger.error("service.child_exited name=%s code=%s", name, child.returncode)
        return 1
    finally:
        for _, child in processes:
            if child.returncode is None:
                try:
                    child.terminate()
                except ProcessLookupError:
                    pass
        try:
            async with asyncio.timeout(shutdown_seconds):
                await asyncio.gather(*(p.wait() for _, p in processes))
        except TimeoutError:
            for _, child in processes:
                if child.returncode is None:
                    try:
                        child.kill()
                    except ProcessLookupError:
                        pass
            await asyncio.gather(*(p.wait() for _, p in processes))
        stopping.cancel()
        await asyncio.gather(stopping, *watchers, return_exceptions=True)
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.remove_signal_handler(sig)


def main():
    logging.basicConfig(level=logging.INFO)
    # 워커 전용 풀은 task당 최대 2개다. API pool 설정은 그대로 유지한다.
    worker_env = dict(os.environ, API_PROCESS_ROLE="control", DB_POOL_SIZE="2",
                      DB_MAX_OVERFLOW="0", DB_BACKGROUND_MAX_CONNECTIONS="2")
    # API fleet manifest는 API 프로세스의 예산이며 이 별도 워커에 적용하지 않는다.
    worker_env.pop("API_FLEET_BUDGET_MANIFEST", None)
    worker_env.pop("API_FLEET_PROCESS_GROUP", None)
    commands = [
        ("morning-call", [sys.executable, "-m", "app.morning_call_worker"], worker_env),
        ("api", [sys.executable, "-m", "app.server", "--host", "0.0.0.0", "--port", "8000"], dict(os.environ)),
    ]
    raise SystemExit(asyncio.run(supervise(commands)))


if __name__ == "__main__":
    main()
