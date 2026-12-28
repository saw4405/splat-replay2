"""波形抽出の資源制限。"""

import asyncio
from pathlib import Path

import pytest

from splat_replay.infrastructure.adapters.video.ffmpeg_waveform import (
    FfmpegWaveformExtractor,
)


@pytest.mark.asyncio
async def test_extract_serializes_work_and_reuses_cached_result(
    tmp_path: Path,
) -> None:
    class Extractor(FfmpegWaveformExtractor):
        def __init__(self) -> None:
            super().__init__()
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.running = 0
            self.maximum = 0
            self.calls = 0

        async def _extract(self, path: Path) -> list[float]:
            self.calls += 1
            self.running += 1
            self.maximum = max(self.maximum, self.running)
            self.started.set()
            try:
                await self.release.wait()
                return [0.5]
            finally:
                self.running -= 1

    first, second = tmp_path / "a.wav", tmp_path / "b.wav"
    first.write_bytes(b"a")
    second.write_bytes(b"b")
    extractor = Extractor()
    task1 = asyncio.create_task(extractor.extract(first))
    await extractor.started.wait()
    task2 = asyncio.create_task(extractor.extract(second))
    await asyncio.sleep(0)
    assert extractor.running == 1
    extractor.release.set()
    assert await asyncio.gather(task1, task2) == [[0.5], [0.5]]
    assert extractor.maximum == 1
    assert await extractor.extract(first) == [0.5]
    assert extractor.calls == 2


@pytest.mark.asyncio
async def test_timeout_cancels_extraction(tmp_path: Path) -> None:
    class Extractor(FfmpegWaveformExtractor):
        TIMEOUT = 0.02

        def __init__(self) -> None:
            super().__init__()
            self.cancelled = False

        async def _extract(self, path: Path) -> list[float]:
            try:
                await asyncio.Event().wait()
            finally:
                self.cancelled = True
            return []

    path = tmp_path / "a.wav"
    path.write_bytes(b"a")
    extractor = Extractor()
    with pytest.raises(TimeoutError):
        await extractor.extract(path)
    assert extractor.cancelled
