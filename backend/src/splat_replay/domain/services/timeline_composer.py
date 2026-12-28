"""録画と設定素材から、手動編集・自動書き出し共通の初期構成を作る。"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace

from splat_replay.domain.config.video_edit import (
    EditCompositionSettings,
    EditSequenceItem,
)
from splat_replay.domain.models.editing_timeline import (
    ClipKind,
    ClipTransform,
    ClipTransition,
    Timeline,
    TimelineCaption,
    TimelineClip,
    TimelineTrack,
)


@dataclass(frozen=True)
class TimelineSource:
    id: str
    name: str
    kind: ClipKind
    duration_seconds: float | None


@dataclass(frozen=True)
class BattleTimelineSource:
    media: TimelineSource
    subtitles: tuple[TimelineCaption, ...] = ()
    death_intervals: tuple[tuple[int, int], ...] = ()


class TimelineComposer:
    def __init__(
        self,
        settings: EditCompositionSettings,
        sources: Mapping[str, TimelineSource],
        fps: int = 60,
    ) -> None:
        self.settings = settings
        self.sources = sources
        self.fps = fps
        self.video: list[TimelineClip] = []
        self.audio: list[list[TimelineClip]] = []
        self.captions: list[TimelineCaption] = []
        self.position = 0
        self.pending_transition: EditSequenceItem | None = None

    def build(self, battles: Sequence[BattleTimelineSource]) -> Timeline:
        self._add_sequence(self.settings.opening)
        for index, battle in enumerate(battles):
            if index:
                self._add_sequence(self.settings.between_battles)
            self._add_battle(battle)
        self._add_sequence(self.settings.ending)
        return Timeline(
            fps=self.fps,
            tracks=(
                TimelineTrack(
                    "battle-video", "映像", "video", tuple(self.video)
                ),
                *(
                    TimelineTrack(
                        f"preset-audio-{index}",
                        f"音源 {index + 1}",
                        "audio",
                        tuple(clips),
                    )
                    for index, clips in enumerate(self.audio or [[]])
                ),
            ),
            captions=tuple(self.captions),
        )

    def _source(self, asset_id: str) -> TimelineSource:
        try:
            return self.sources[asset_id]
        except KeyError as exc:
            raise ValueError(
                f"動画構成の素材が見つかりません ({asset_id})"
            ) from exc

    def _duration(self, source: TimelineSource) -> int:
        if source.duration_seconds is None or source.duration_seconds <= 0:
            raise ValueError(f"素材の長さが分かりません ({source.name})")
        return max(1, round(source.duration_seconds * self.fps))

    def _transition(
        self, item: EditSequenceItem | None, length: int
    ) -> ClipTransition | None:
        if (
            item is None
            or item.transition is None
            or not self.video
            or self.video[-1].end_frame != self.position
        ):
            return None
        previous = self.video[-1]
        previous_overlap = (
            previous.transition.duration_frames if previous.transition else 0
        )
        duration = min(
            previous.duration_frames - previous_overlap - 1,
            length - 1,
            round(item.transition_seconds * self.fps),
        )
        if duration <= 0:
            return None
        return ClipTransition(item.transition, duration)

    def _add_sequence(self, items: Sequence[EditSequenceItem]) -> None:
        for item in items:
            visual = (
                self._source(item.visual_asset_id)
                if item.visual_asset_id
                else None
            )
            audio = (
                self._source(item.audio_asset_id)
                if item.audio_asset_id
                else None
            )
            if visual is None and audio is None:
                if item.transition:
                    self.pending_transition = item
                continue
            if visual and visual.kind not in ("video", "image"):
                raise ValueError(
                    "映像素材には画像または動画を指定してください"
                )
            if audio and audio.kind != "audio":
                raise ValueError("音源素材には音声ファイルを指定してください")
            if item.duration_seconds is not None:
                length = max(1, round(item.duration_seconds * self.fps))
            elif visual and visual.kind == "image":
                length = 2 * self.fps
            else:
                source = visual or audio
                assert source is not None
                length = self._duration(source)
            if visual and visual.kind == "video":
                length = min(length, self._duration(visual))
            transition = (
                self._transition(
                    item if item.transition else self.pending_transition,
                    length,
                )
                if visual
                else None
            )
            start = self.position - (
                transition.duration_frames if transition else 0
            )
            if visual:
                self.pending_transition = None
                self.video.append(
                    TimelineClip(
                        f"visual-{len(self.video)}",
                        visual.name,
                        visual.kind,
                        start,
                        length,
                        asset_id=visual.id,
                        transform=ClipTransform(fit_canvas=True),
                        volume=item.visual_volume,
                        transition=transition,
                    )
                )
            if audio:
                if not visual and item.transition:
                    self.pending_transition = item
                track_index = next(
                    (
                        index
                        for index, track in enumerate(self.audio)
                        if track[-1].end_frame <= start
                    ),
                    len(self.audio),
                )
                if track_index == len(self.audio):
                    self.audio.append([])
                track = self.audio[track_index]
                track.append(
                    TimelineClip(
                        f"audio-{track_index}-{len(track)}",
                        audio.name,
                        "audio",
                        start,
                        min(length, self._duration(audio)),
                        asset_id=audio.id,
                        volume=item.audio_volume,
                    )
                )
            self.position = start + length

    def _add_battle(self, battle: BattleTimelineSource) -> None:
        length = self._duration(battle.media)
        mode = self.settings.death_mode
        cursor = 0
        if mode != "keep":
            for start, end in sorted(battle.death_intervals):
                if not cursor <= start < end <= length:
                    continue
                self._add_section(battle, cursor, start)
                if mode == "speed":
                    self._add_section(
                        battle,
                        start,
                        end,
                        self.settings.death_speed,
                        mute=True,
                    )
                cursor = end
        self._add_section(battle, cursor, length)

    def _add_section(
        self,
        battle: BattleTimelineSource,
        first: int,
        last: int,
        speed: float = 1,
        *,
        mute: bool = False,
    ) -> None:
        if last <= first:
            return
        length = max(1, round((last - first) / speed))
        speed = (last - first) / length
        transition = self._transition(self.pending_transition, length)
        self.pending_transition = None
        if transition:
            self.position -= transition.duration_frames
        clip_id = f"visual-{len(self.video)}"
        self.video.append(
            TimelineClip(
                clip_id,
                battle.media.name,
                "video",
                self.position,
                length,
                asset_id=battle.media.id,
                transform=ClipTransform(fit_canvas=True),
                source_frame=first,
                speed=speed,
                muted=mute,
                transition=transition,
            )
        )
        for cue in battle.subtitles:
            start, end = max(cue.start_frame, first), min(cue.end_frame, last)
            if start >= end:
                continue
            output_start = self.position + round((start - first) / speed)
            output_end = self.position + round((end - first) / speed)
            if output_start < output_end:
                self.captions.append(
                    replace(
                        cue,
                        id=f"cue-{len(self.captions)}",
                        start_frame=output_start,
                        end_frame=output_end,
                        clip_id=clip_id,
                    )
                )
        self.position += length
