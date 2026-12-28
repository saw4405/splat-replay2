"""リザルトの型どうしで共有する、計画と録画の映像。"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from ..media import read_frames
from ..props import ResultPlan
from .compositing import Image
from .stage import Stage

PRE, POST = 0.42, 0.10  # 見せ場の山の前後に見せる秒数


class ResultView:
    def __init__(self, stage: Stage, plan: ResultPlan, source: Path) -> None:
        self.stage = stage
        self.plan = plan
        self._source = source

    def reel(self, t: float, low: int) -> list[Image]:
        """見せ場の映像。上の表示と、low より下の撃破通知は切り落とす。"""

        def make() -> list[Image]:
            out: list[Image] = []
            count = round((PRE + POST) * 60)
            for f in read_frames(
                self._source, fps=60, start=t - PRE - 0.004, count=count
            ):
                q = f[low - 594 : low].astype(np.float32)
                gray = q.mean(2, keepdims=True)
                strong = (gray + (q - gray) * 1.12 - 128) * 1.08 + 134
                out.append(strong.clip(0, 255).astype(np.uint8))
            return out

        return self.stage.once(("reel", t, low), make)
