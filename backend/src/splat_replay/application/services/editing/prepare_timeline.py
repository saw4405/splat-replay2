"""既存録画と登録素材を初期タイムラインへ変換する。"""

import asyncio
import hashlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Protocol

from splat_replay.application.interfaces import FileSystemPort, VideoEditorPort
from splat_replay.application.services.common.subtitle_converter import (
    SubtitleConverter,
)
from splat_replay.domain.config.video_edit import EditCompositionSettings
from splat_replay.domain.models.editing_timeline import (
    Timeline,
    TimelineCaption,
)
from splat_replay.domain.models.game_mode import GameMode
from splat_replay.domain.models.video_asset import VideoAsset
from splat_replay.domain.services.timeline_composer import (
    BattleTimelineSource,
    TimelineComposer,
    TimelineSource,
)


class DeathIntervalDetector(Protocol):
    async def detect(self, path: Path) -> tuple[tuple[float, float], ...]:
        """両端が確認できた区間を素材内の秒数で返す。"""
        raise NotImplementedError


def recording_asset_id(asset: VideoAsset) -> str:
    return "recording-" + hashlib.sha256(asset.video.name.encode()).hexdigest()


class PrepareTimeline:
    def __init__(
        self,
        video_editor: VideoEditorPort,
        file_system: FileSystemPort,
        death_detector: DeathIntervalDetector | None = None,
    ) -> None:
        self.video_editor = video_editor
        self.file_system = file_system
        self.death_detector = death_detector

    async def build(
        self,
        group: Sequence[VideoAsset],
        settings: EditCompositionSettings,
        presets: Mapping[str, TimelineSource],
    ) -> Timeline:
        fps = 60
        ordered = sorted(
            group,
            key=lambda asset: (
                asset.metadata.started_at.isoformat()
                if asset.metadata and asset.metadata.started_at
                else "",
                asset.video.name,
            ),
        )
        battles = [
            await self._battle(asset, fps, settings) for asset in ordered
        ]
        return TimelineComposer(settings, presets, fps).build(battles)

    async def _battle(
        self, asset: VideoAsset, fps: int, settings: EditCompositionSettings
    ) -> BattleTimelineSource:
        duration = await self.video_editor.get_video_length(asset.video)
        source = TimelineSource(
            recording_asset_id(asset), asset.video.name, "video", duration
        )
        captions: list[TimelineCaption] = []
        if asset.subtitle and self.file_system.is_file(asset.subtitle):
            subtitle = await asyncio.to_thread(
                self.file_system.read_bytes, asset.subtitle
            )
            for block in SubtitleConverter.from_srt(
                subtitle.decode("utf-8-sig")
            ):
                start = max(0, round(block.start_time * fps))
                end = round(block.end_time * fps)
                if end > start:
                    captions.append(
                        TimelineCaption(
                            str(block.index), start, end, block.text
                        )
                    )
        intervals: tuple[tuple[int, int], ...] = ()
        if (
            settings.death_mode != "keep"
            and asset.metadata
            and asset.metadata.game_mode == GameMode.BATTLE
        ):
            if self.death_detector is None:
                raise RuntimeError("デス区間の検出機能を利用できません")
            intervals = tuple(
                (round(start * fps), round(end * fps))
                for start, end in await self.death_detector.detect(asset.video)
            )
        return BattleTimelineSource(source, tuple(captions), intervals)
