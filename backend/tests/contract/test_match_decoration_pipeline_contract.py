"""演出入りの試合と付けられない試合が混ざっても、つながり、元録画が残る。"""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock

import numpy as np
import pytest
import structlog

from splat_replay.application.interfaces.match_decoration import (
    DrawnThumbnail,
    Lineup,
    MatchDecorationError,
    MatchOutcome,
    MatchPast,
    SpokenHistory,
    ThumbnailRequest,
)
from splat_replay.application.services.common.progress import ProgressEvent
from splat_replay.application.services.editing.match_decoration import (
    MatchDecorationService,
)
from splat_replay.domain.config import VideoStorageSettings
from splat_replay.domain.models import (
    BattleResult,
    Judgement,
    Match,
    RecordingMetadata,
    Rule,
    Stage,
    VideoAsset,
)
from splat_replay.domain.models.match_story import MatchRecord
from splat_replay.infrastructure.repositories.video_asset_repo import (
    FileVideoAssetRepository,
)

from test_retention_pipeline_contract import _binary, _make_editor

pytestmark = pytest.mark.contract


class _SecondMatchFails:
    """1試合目は赤い動画に替え、2試合目は読めないことにする。"""

    def __init__(self, workspace: Path, decorated: Path) -> None:
        self.workspace = workspace
        self.decorated = decorated
        self.calls = 0

    def is_available(self) -> bool:
        return True

    def prepare_workspace(self) -> Path:
        self.clear_workspace()
        self.workspace.mkdir()
        return self.workspace

    def clear_workspace(self) -> None:
        shutil.rmtree(self.workspace, ignore_errors=True)

    def free_space(self) -> int:
        return 10**12

    def size_of(self, video: Path) -> int:
        return video.stat().st_size

    def match_key(self, asset: VideoAsset) -> str:
        return asset.video.stem

    async def decorate(
        self,
        asset: VideoAsset,
        output: Path,
        past: MatchPast,
        cancel_event: Event,
        *,
        opening: bool = False,
        shots: int = 0,
        lineup: Lineup | None = None,
    ) -> MatchOutcome:
        _ = asset, past, cancel_event, opening, shots, lineup
        self.calls += 1
        if self.calls > 1:
            raise MatchDecorationError("時計を読めません")
        shutil.copy2(self.decorated, output)
        return MatchOutcome(("start_0",))

    async def reencode(
        self, asset: VideoAsset, output: Path, cancel_event: Event
    ) -> None:
        _ = cancel_event
        shutil.copy2(asset.video, output)

    def load_history(self) -> SpokenHistory:
        return {}

    def save_history(self, history: SpokenHistory) -> None:
        _ = history

    async def draw_thumbnail(
        self, request: ThumbnailRequest, cancel_event: Event
    ) -> DrawnThumbnail:
        _ = cancel_event
        _ = request
        raise MatchDecorationError("案がありません")

    def load_designs(self) -> dict[str, str]:
        return {}

    def save_designs(self, designs: dict[str, str]) -> None:
        _ = designs

    def load_records(self) -> list[MatchRecord]:
        return []

    def save_records(self, records: Sequence[MatchRecord]) -> None:
        _ = records


def _video(path: Path, color: str) -> Path:
    command = [_binary("ffmpeg"), "-nostdin", "-v", "error"]
    command += ["-f", "lavfi", "-i", f"color=c={color}:s=320x180:r=30:d=1"]
    command += ["-f", "lavfi", "-i", "sine=sample_rate=48000:duration=1"]
    command += ["-c:v", "libx264", "-preset", "ultrafast"]
    command += ["-pix_fmt", "yuv420p", "-c:a", "aac", str(path)]
    subprocess.run(command, check=True, timeout=30)
    return path


def _mean_color(video: Path, seconds: float) -> list[float]:
    command = [_binary("ffmpeg"), "-nostdin", "-v", "error"]
    command += ["-ss", str(seconds), "-i", str(video), "-map", "0:v:0"]
    command += ["-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    data = subprocess.run(
        command, check=True, capture_output=True, timeout=30
    ).stdout
    return np.frombuffer(data, np.uint8).reshape(-1, 3).mean(0).tolist()


@pytest.mark.asyncio
async def test_mixed_group_is_joined_and_only_undecorated_source_is_kept(
    tmp_path: Path,
) -> None:
    storage = VideoStorageSettings(
        base_dir=tmp_path / "storage", keep_recordings_after_edit=False
    )
    logger = structlog.get_logger()
    repository = FileVideoAssetRepository(storage, logger, MagicMock())
    names = []
    for index in range(2):
        metadata = RecordingMetadata(
            started_at=datetime(2026, 1, 1, 12, index * 10),
            judgement=Judgement.WIN,
            result=BattleResult(
                match=Match.X,
                rule=Rule.SPLAT_ZONES,
                stage=Stage.UMAMI_RUINS,
                kill=1,
                death=0,
                special=0,
            ),
        )
        asset = repository.save_recording(
            _video(tmp_path / f"{index}.mkv", "blue"),
            None,
            np.zeros((1080, 1920, 3), np.uint8),
            metadata,
        )
        names.append(asset.video.name)
    editor = _make_editor(repository, storage)
    editor.settings.decorate_matches = True
    editor.match_decoration = MatchDecorationService(
        _SecondMatchFails(
            tmp_path / "work", _video(tmp_path / "red.mkv", "red")
        ),
        logger,
    )
    events: list[ProgressEvent] = []

    def listen(event: ProgressEvent) -> None:
        events.append(event)

    editor.progress.add_listener(listen)

    (output,) = await editor.execute()

    red, blue = _mean_color(output, 0.5), _mean_color(output, 1.6)
    assert red[0] > 200 and red[2] < 60
    assert blue[2] > 200 and blue[0] < 60
    assert repository.list_recordings() == []
    kept = [p.name for p in storage.retained_recorded_dir.glob("*.mkv")]
    assert kept == [names[1]]
    metadata_json = json.loads(output.with_suffix(".json").read_text("utf-8"))
    # 後片付けの前に落ちても、再開したときに同じ録画を残せる
    assert json.loads(
        metadata_json["splat_replay_retained_source_recordings"]
    ) == [names[1]]
    assert not (tmp_path / "work").exists()
    notice = next(e.notice for e in events if e.kind == "finish")
    assert notice is not None
    assert "12:10" in notice and "12:00" not in notice
