import asyncio
import os
import sys

from app.service_processes import supervise


async def test_failed_worker_terminates_api_sibling(tmp_path):
    pidfile = tmp_path / "api.pid"
    command = [sys.executable, "-c", f"import os,time,pathlib; pathlib.Path({str(pidfile)!r}).write_text(str(os.getpid())); time.sleep(30)"]
    failing = [sys.executable, "-c", "import time; time.sleep(.2); raise SystemExit(7)"]
    result = await asyncio.wait_for(supervise([
        ("api", command, dict(os.environ)),
        ("worker", failing, dict(os.environ)),
    ], shutdown_seconds=1), timeout=5)
    assert result == 1
    pid = int(pidfile.read_text())
    import pytest
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
