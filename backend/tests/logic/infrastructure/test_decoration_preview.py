"""画面に見せる途中の絵。書けなくても、演出は止めない。"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from splat_replay.application.interfaces.decoration_progress import (
    DecorationFrame,
)
from splat_replay.infrastructure.adapters.decoration.job import JobFolder
from splat_replay.infrastructure.adapters.decoration.preview import (
    StatusWriter,
    save_shot,
)


def test_unwritable_preview_is_ignored(tmp_path: Path) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("ここはフォルダにできない")
    status = StatusWriter(JobFolder(blocked), blocked / "images")

    save_shot(blocked / "images", "raw", 0, np.zeros((9, 16, 3), np.uint8))
    status.plan([DecorationFrame(0, 0.0)], [])
    status.drawn(1, 1)


def test_frame_is_ready_only_with_both_pictures(tmp_path: Path) -> None:
    folder = JobFolder(tmp_path)
    images = tmp_path / "images"
    status = StatusWriter(folder, images)
    status.plan([DecorationFrame(0, 0.0), DecorationFrame(240, 4.0)], [])
    picture = np.zeros((9, 16, 3), np.uint8)
    save_shot(images, "raw", 0, picture)
    save_shot(images, "decorated", 0, picture)
    save_shot(images, "raw", 240, picture)

    status.drawn(1, 2)

    snapshot = folder.read_status()
    assert snapshot is not None
    assert [f.ready for f in snapshot.frames] == [True, False]
