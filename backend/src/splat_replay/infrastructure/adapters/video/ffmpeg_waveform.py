"""FFmpeg の音声を間引き、元の時間軸に沿ったピーク値を返す。"""

from __future__ import annotations

import asyncio
import json
import math
import sys
from collections import OrderedDict
from pathlib import Path

from splat_replay.infrastructure.adapters.video.bounded_subprocess import (
    run_bounded_subprocess,
)

IS_WINDOWS = sys.platform == "win32"


class FfmpegWaveformExtractor:
    """同時に一件だけ、時間と入力長を制限して波形を計算する。"""

    MAX_DURATION = 4 * 60 * 60
    MAX_PEAKS = 512
    TIMEOUT = 60
    CACHE_SIZE = 32

    def __init__(self) -> None:
        self._lock = asyncio.Semaphore(1)
        self._cache: OrderedDict[tuple[Path, int, int], list[float]] = (
            OrderedDict()
        )

    async def extract(self, path: Path) -> list[float]:
        stat = path.stat()
        key = (path.resolve(), stat.st_size, stat.st_mtime_ns)
        if key in self._cache:
            self._cache.move_to_end(key)
            return list(self._cache[key])
        return await asyncio.wait_for(
            self._extract_locked(path, key), self.TIMEOUT
        )

    async def _extract_locked(
        self, path: Path, key: tuple[Path, int, int]
    ) -> list[float]:
        async with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return list(self._cache[key])
            peaks = await self._extract(path)
            self._cache[key] = peaks
            self._cache.move_to_end(key)
            while len(self._cache) > self.CACHE_SIZE:
                self._cache.popitem(last=False)
            return list(peaks)

    @staticmethod
    async def _stop(process: asyncio.subprocess.Process) -> None:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.wait()

    async def _extract(self, path: Path) -> list[float]:
        probe_command = [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "format=duration:stream=duration,sample_rate",
            "-of",
            "json",
            str(path),
        ]
        try:
            if IS_WINDOWS:
                probe_result = await run_bounded_subprocess(
                    probe_command, timeout=self.TIMEOUT, max_output=1024 * 1024
                )
                stdout, returncode = (
                    probe_result.stdout,
                    probe_result.returncode,
                )
            else:
                probe = await asyncio.create_subprocess_exec(
                    *probe_command,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    stdout, _ = await probe.communicate()
                finally:
                    await self._stop(probe)
                returncode = probe.returncode
        except FileNotFoundError as exc:
            raise RuntimeError("FFprobe が見つかりません") from exc
        if returncode != 0:
            raise ValueError("素材の音声情報を読み取れません")
        try:
            metadata = json.loads(stdout)
            streams = metadata["streams"]
            if not streams:
                return []
            duration = float(
                metadata.get("format", {}).get("duration")
                or streams[0].get("duration")
            )
            sample_rate = int(streams[0]["sample_rate"])
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError("素材の長さを確認できません") from exc
        if (
            not math.isfinite(duration)
            or duration <= 0
            or duration > self.MAX_DURATION
        ):
            raise ValueError("波形を表示できる素材の長さは4時間までです")

        if not 1 <= sample_rate <= 384000:
            raise ValueError("素材のサンプルレートを確認できません")
        count = min(self.MAX_PEAKS, max(1, math.ceil(duration * 10)))
        chunk_size = min(
            65536, max(1, math.floor(duration * sample_rate / count))
        )
        max_frames = math.ceil((duration + 1) * sample_rate / chunk_size) + 2
        peaks = [0.0] * count
        filters = (
            "aformat=channel_layouts=mono,asetpts=PTS-STARTPTS,"
            f"asetnsamples=n={chunk_size}:p=0,astats=metadata=1:reset=1,"
            "ametadata=print:key=lavfi.astats.Overall.Peak_level:file='pipe\\:1'"
        )
        command = [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-vn",
            "-af",
            filters,
            "-f",
            "null",
            "-",
        ]
        frames = 0
        timestamp = 0.0

        def add_line(line: bytes) -> None:
            nonlocal frames, timestamp
            if line.startswith(b"frame:"):
                frames += 1
                if frames > max_frames:
                    raise ValueError("素材の音声が表示可能な長さを超えました")
                try:
                    timestamp = float(line.split(b"pts_time:", 1)[1].strip())
                except (IndexError, ValueError) as exc:
                    raise ValueError("素材の音声時刻を確認できません") from exc
                if (
                    not math.isfinite(timestamp)
                    or timestamp < 0
                    or timestamp > duration + 1
                ):
                    raise ValueError("素材の音声時刻を確認できません")
            elif line.startswith(b"lavfi.astats.Overall.Peak_level="):
                try:
                    db = float(line.split(b"=", 1)[1])
                except ValueError as exc:
                    raise ValueError("素材の音量を確認できません") from exc
                if math.isnan(db) or db == math.inf:
                    raise ValueError("素材の音量を確認できません")
                amplitude = min(1.0, 10 ** (db / 20))
                bucket = min(count - 1, int(timestamp * count / duration))
                peaks[bucket] = max(peaks[bucket], amplitude)

        try:
            if IS_WINDOWS:
                result = await run_bounded_subprocess(
                    command, timeout=self.TIMEOUT, max_output=32 * 1024 * 1024
                )
                for line in result.stdout.splitlines():
                    add_line(line)
                code = result.returncode
            else:
                process = await asyncio.create_subprocess_exec(
                    *command,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    assert process.stdout is not None
                    while line := await process.stdout.readline():
                        add_line(line)
                    code = await process.wait()
                finally:
                    await self._stop(process)
        except FileNotFoundError as exc:
            raise RuntimeError("FFmpeg が見つかりません") from exc
        if code != 0:
            raise ValueError("素材の音声を読み取れません")
        return peaks if frames else []
