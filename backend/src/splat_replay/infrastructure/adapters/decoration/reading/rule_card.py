"""試合前のルール画面が、いつ消えるかを読む。"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from ..gate import Gate
from ..media import read_frames

_FPS = 20
_SPLASH = (800, 400, 1120, 580)  # ルール名の後ろの、黒いしぶきの中央


def read_card_end(path: Path, gate: Gate) -> float | None:
    """ルール名のしぶきが最後に見えた時刻。見えなければ None。"""
    end = None
    frames = read_frames(path, fps=_FPS, seconds=9, box=_SPLASH, gate=gate)
    for i, f in enumerate(frames):
        small = cv2.resize(f, (32, 18), interpolation=cv2.INTER_AREA)
        if np.mean(small.max(-1) < 40) > 0.35:
            end = i / _FPS
    return end
