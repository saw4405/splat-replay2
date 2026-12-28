"""Windows 向け子プロセスの中断・時間と出力の上限。"""

import asyncio
import subprocess
import sys
from typing import Any

import pytest

import splat_replay.infrastructure.adapters.video.bounded_subprocess as bounded


@pytest.mark.asyncio
async def test_cancellation_reaps_child(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = subprocess.Popen
    started: list[subprocess.Popen[Any]] = []

    def track(*args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        process = original(*args, **kwargs)
        started.append(process)
        return process

    monkeypatch.setattr(bounded.subprocess, "Popen", track)
    task = asyncio.create_task(
        bounded.run_bounded_subprocess(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            timeout=5,
            max_output=1024,
        )
    )

    async def wait_for_start() -> None:
        while not started:
            await asyncio.sleep(0.01)

    await asyncio.wait_for(wait_for_start(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert started[0].poll() is not None


@pytest.mark.asyncio
async def test_timeout_and_output_limit_stop_children(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = subprocess.Popen
    started: list[subprocess.Popen[Any]] = []

    def track(*args: Any, **kwargs: Any) -> subprocess.Popen[Any]:
        process = original(*args, **kwargs)
        started.append(process)
        return process

    monkeypatch.setattr(bounded.subprocess, "Popen", track)
    with pytest.raises(TimeoutError):
        await bounded.run_bounded_subprocess(
            [sys.executable, "-c", "import time; time.sleep(10)"],
            timeout=0.1,
            max_output=1024,
        )
    assert started[0].poll() is not None
    with pytest.raises(ValueError):
        await bounded.run_bounded_subprocess(
            [sys.executable, "-c", "import sys; sys.stdout.write('x' * 4096)"],
            timeout=5,
            max_output=1024,
        )
    assert started[1].poll() is not None
