"""Shutdown ordering is controlled by events, never by elapsed time."""
import asyncio
import json
import threading
from contextlib import contextmanager
from pathlib import Path

import pytest

from app.services.common import command_stages as d


@pytest.mark.parametrize("failure", [None, OSError, ValueError])
def test_shutdown_joins_inflight_write_and_persists_its_failure(tmp_path, monkeypatch, failure):
    path = tmp_path / "command-stages.jsonl"
    monkeypatch.setenv("COMMAND_STAGE_LOG", str(path))
    original_open = Path.open
    release = threading.Event()
    finished = threading.Event()

    async def scenario():
        loop = asyncio.get_running_loop()
        entered = asyncio.Event()
        first = True

        @contextmanager
        def blocked_open(destination, *args, **kwargs):
            nonlocal first
            if destination == path and first:
                first = False
                loop.call_soon_threadsafe(entered.set)
                try:
                    assert release.wait(5), "test did not release writer"
                    if failure:
                        raise failure("injected write failure")
                    with original_open(destination, *args, **kwargs) as handle:
                        yield handle
                finally:
                    finished.set()
            else:
                with original_open(destination, *args, **kwargs) as handle:
                    yield handle

        monkeypatch.setattr(Path, "open", blocked_open)
        with d.phase("intent_commit"):
            pass
        d.start_collection(interval_seconds=0)
        await asyncio.wait_for(entered.wait(), 5)
        stop = asyncio.create_task(d.stop_collection())
        second_stop = asyncio.create_task(d.stop_collection())
        # Both stop calls execute before this scheduled checkpoint. A stop that
        # abandons its executor thread completes while the writer is still gated.
        for _ in range(2):
            checkpoint = asyncio.Event()
            loop.call_soon(checkpoint.set)
            await checkpoint.wait()
        try:
            assert not stop.done(), "stop abandoned the running writer"
            assert not second_stop.done(), "concurrent stop escaped the join"
            assert d.start_collection(interval_seconds=0) is False
        finally:
            release.set()
            await asyncio.gather(stop, second_stop)
            assert await asyncio.to_thread(finished.wait, 5)
        d.drain_on_shutdown()
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        assert rows[-1]["final"] is True
        assert rows[-1]["write_failures"] == (1 if failure else 0)
        assert rows[-1]["dropped"] == (2 if failure else 0)
        assert sum(row["event"] == "command_stage" for row in rows) == (0 if failure else 1)

    d.reset()
    try:
        asyncio.run(scenario())
    finally:
        release.set()
        d.reset()



def test_a_cancelled_shutdown_still_writes_the_final_marker(tmp_path, monkeypatch):
    """Cancelling the shutdown must not leave a file that merely stops."""
    path = tmp_path / "command-stages.jsonl"
    monkeypatch.setenv("COMMAND_STAGE_LOG", str(path))
    original_open = Path.open
    release = threading.Event()

    async def scenario():
        loop = asyncio.get_running_loop()
        entered = asyncio.Event()
        first = True

        @contextmanager
        def blocked_open(destination, *args, **kwargs):
            nonlocal first
            if destination == path and first:
                first = False
                loop.call_soon_threadsafe(entered.set)
                assert release.wait(5), "test did not release writer"
            with original_open(destination, *args, **kwargs) as handle:
                yield handle

        monkeypatch.setattr(Path, "open", blocked_open)
        with d.phase("intent_commit"):
            pass
        d.start_collection(interval_seconds=0)
        await asyncio.wait_for(entered.wait(), 5)
        shutdown = asyncio.create_task(d.stop_and_drain())
        checkpoint = asyncio.Event()
        loop.call_soon(checkpoint.set)
        await checkpoint.wait()
        assert not shutdown.done(), "shutdown abandoned the running writer"
        shutdown.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await shutdown
        rows = [json.loads(line) for line in path.read_text().splitlines()]
        assert rows[-1]["event"] == "command_stage_drain" and rows[-1]["final"] is True
        assert sum(row["event"] == "command_stage" for row in rows) == 1

    d.reset()
    try:
        asyncio.run(scenario())
    finally:
        release.set()
        d.reset()

