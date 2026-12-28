"""演出の読み取りは、1回のデコードにまとめ、区切っても、同じコマを読む。

コマや画素がずれると、読み取りの結果が静かに変わる。ffmpeg の版にも依るので、
実際の動画で確かめる。
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from splat_replay.infrastructure.adapters.decoration.gate import OpenGate
from splat_replay.infrastructure.adapters.decoration.media import (
    CAN_SIZE,
    SCAN_FPS,
    SQUAD_BAND,
    Image,
    ScanFrame,
    read_frames,
    read_gray,
    read_scan,
)

pytestmark = pytest.mark.contract


@pytest.fixture
def recording(tmp_path: Path) -> Path:
    """録画と同じ形式（ミリ秒刻みの mkv・60fps）の、毎コマ変わる映像。"""
    if not shutil.which("ffmpeg"):
        pytest.skip("release contract requires ffmpeg on PATH")
    path = tmp_path / "録画.mkv"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i"]
        + ["testsrc2=size=1920x1080:rate=60:duration=2.5"]
        + ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
        + ["-colorspace", "bt709", "-color_range", "tv", str(path)],
        check=True,
    )
    return path


def _same(got: list[Image], want: list[Image]) -> bool:
    return len(got) == len(want) and all(
        np.array_equal(a, b) for a, b in zip(got, want, strict=True)
    )


def test_one_decode_in_parts_gives_the_same_frames(recording: Path) -> None:
    gate = OpenGate()
    found: dict[str, list[ScanFrame]] = {kind: [] for kind in SCAN_FPS}

    for start, seconds in ((0.0, 1.0), (1.0, None)):
        for q in read_scan(recording, start, seconds, gate):
            found[q.kind].append(q)

    for kind, fps in SCAN_FPS.items():
        assert [q.index for q in found[kind]] == list(range(len(found[kind])))
        box = SQUAD_BAND if kind == "squad" else (0, 0, 1920, 1080)
        want = list(read_frames(recording, fps=fps, box=box))
        assert _same([q.image for q in found[kind]], want)
    w, h = CAN_SIZE
    small = read_gray(
        recording,
        start=0,
        seconds=9,
        filters=f"fps={SCAN_FPS['squad']},scale={w}:{h}:flags=area",
        size=CAN_SIZE,
        gate=gate,
    )
    assert _same(
        [q.small for q in found["squad"] if q.small is not None], list(small)
    )
