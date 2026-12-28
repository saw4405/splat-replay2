"""解決済みの素材を編集タイムラインから出力するポート。"""

from collections.abc import Callable, Mapping
from pathlib import Path
from threading import Event
from typing import Protocol

from splat_replay.domain.models.editing_timeline import Timeline
from splat_replay.domain.config.video_edit import EditCompositionSettings
from splat_replay.domain.models.video_asset import VideoAsset


class TimelineRenderer(Protocol):
    async def render(
        self,
        timeline: Timeline,
        sources: Mapping[str, Path],
        target: Path,
        *,
        crf: int = 20,
        burn_captions: bool = False,
        on_progress: Callable[[int], None] | None = None,
        cancel_event: Event | None = None,
    ) -> None:
        raise NotImplementedError


class RecordedTimelineEditing(Protocol):
    """既存の録画後処理に対するタイムライン編集の入口。"""

    def claimed_recordings(self) -> set[Path]:
        raise NotImplementedError

    def manual_recordings(self) -> set[Path]:
        raise NotImplementedError

    async def render_recorded_group(
        self,
        group: list[VideoAsset],
        settings: EditCompositionSettings,
        target: Path,
        cancel_event: Event,
        decorated: Mapping[Path, Path],
    ) -> Timeline:
        raise NotImplementedError
