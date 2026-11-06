"""250ms間隔の黒帯診断が1フレーム分の時間予算を超えないことを確認する。"""

from __future__ import annotations

from time import perf_counter

import numpy as np
import pytest

from splat_replay.domain.models import as_frame
from splat_replay.infrastructure.adapters.capture.pillarbox_detector import (
    classify_pillarbox_frame,
)


@pytest.mark.perf
def test_full_hd_pillarbox_diagnosis_fits_one_frame_budget() -> None:
    frame = np.full((1080, 1920, 3), 90, dtype=np.uint8)
    frame[:, :240] = 0
    frame[:, -240:] = 0
    typed_frame = as_frame(frame)
    classify_pillarbox_frame(typed_frame)
    started = perf_counter()
    for _ in range(20):
        assert classify_pillarbox_frame(typed_frame) == "pillarboxed"
    assert (perf_counter() - started) / 20 < 1 / 30
