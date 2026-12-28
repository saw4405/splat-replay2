"""Windows の Selector loop でも中断できるサブプロセス実行。"""

from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Sequence


async def run_bounded_subprocess(
    command: Sequence[str], *, timeout: float, max_output: int
) -> subprocess.CompletedProcess[bytes]:
    """出力を一時ファイルへ流し、終了・中断時に子プロセスを回収する。"""
    stopped = threading.Event()

    def run() -> subprocess.CompletedProcess[bytes]:
        if stopped.is_set():
            raise InterruptedError("サブプロセスを中断しました")
        with tempfile.TemporaryFile() as output:
            process = subprocess.Popen(
                list(command),
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            deadline = time.monotonic() + timeout
            try:
                while process.poll() is None:
                    if stopped.wait(0.05):
                        raise InterruptedError("サブプロセスを中断しました")
                    if time.monotonic() >= deadline:
                        raise TimeoutError(
                            "サブプロセスが時間内に終了しませんでした"
                        )
                    if os.fstat(output.fileno()).st_size > max_output:
                        raise ValueError(
                            "サブプロセスの出力が上限を超えました"
                        )
                if os.fstat(output.fileno()).st_size > max_output:
                    raise ValueError("サブプロセスの出力が上限を超えました")
                output.seek(0)
                return subprocess.CompletedProcess(
                    list(command), process.returncode, output.read()
                )
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait()

    task = asyncio.create_task(asyncio.to_thread(run))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        stopped.set()
        try:
            await asyncio.shield(task)
        except (Exception, asyncio.CancelledError):
            pass
        raise
