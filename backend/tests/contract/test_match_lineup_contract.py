"""始まりのずれた録画でも、ルール画面の白が同じ時刻に明ける。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from splat_replay.application.interfaces.match_decoration import (
    Lineup,
    LineupMatch,
)
from splat_replay.infrastructure.adapters.decoration.gate import OpenGate
from splat_replay.infrastructure.adapters.decoration.lineup import plan_lineup
from splat_replay.infrastructure.adapters.decoration.media import read_frames

from test_retention_pipeline_contract import _binary

pytestmark = pytest.mark.contract


def _recording(path: Path, white: float) -> Path:
    """white 秒に0.5秒の白が明け、その9.7秒後に GO! の光が出る。"""
    flash = f"between(t,{white - 0.5},{white})+between(t,{white + 9.7},99)"
    command = [_binary("ffmpeg"), "-nostdin", "-v", "error"]
    command += ["-f", "lavfi", "-i", "color=c=navy:s=320x180:r=30:d=20"]
    command += ["-vf", f"drawbox=c=white:t=fill:enable='{flash}'"]
    command += ["-c:v", "libx264", "-preset", "ultrafast"]
    command += ["-pix_fmt", "yuv420p", str(path)]
    subprocess.run(command, check=True, timeout=30)
    return path


def test_recordings_with_different_heads_are_aligned(tmp_path: Path) -> None:
    videos = [
        _recording(tmp_path / f"{i}.mkv", white)
        for i, white in enumerate((3.8, 7.5))
    ]
    matches = tuple(LineupMatch(video, None) for video in videos)
    folder = tmp_path / "lineup"

    plans = [
        plan_lineup(Lineup(i, matches), folder, OpenGate()) for i in (0, 1)
    ]

    assert [p.white for p in plans] == pytest.approx([3.8, 7.5], abs=0.05)
    # 並びの映像の中では、2試合とも同じコマで白が明ける
    ends = [0.0, 0.0]
    for i, f in enumerate(read_frames(plans[0].sheet, fps=30, seconds=9)):
        for j in (0, 1):
            if f[300, 480 + 960 * j].min() > 200:
                ends[j] = i / 30
    assert ends == pytest.approx([plans[0].sheet_white] * 2, abs=0.05)
