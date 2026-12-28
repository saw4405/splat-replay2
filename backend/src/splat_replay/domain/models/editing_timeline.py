"""自動構成、手動編集、書き出しで共有するタイムライン。"""

import math
import re
from dataclasses import dataclass, field
from typing import Literal


ClipKind = Literal["video", "image", "audio", "text"]
TrackKind = Literal["video", "audio"]
TransitionKind = Literal["dissolve", "fade", "wipe_left", "wipe_right"]
KeyframeProperty = Literal["x", "y", "scale", "opacity", "volume"]


@dataclass(frozen=True)
class ClipTransform:
    x: float = 0.0
    y: float = 0.0
    scale: float = 1.0
    rotation: float = 0.0
    opacity: float = 1.0
    crop_left: float = 0.0
    crop_top: float = 0.0
    crop_right: float = 0.0
    crop_bottom: float = 0.0
    brightness: float = 0.0
    saturation: float = 1.0
    contrast: float = 1.0
    blur: float = 0.0
    fit_canvas: bool = False

    def __post_init__(self) -> None:
        ranges = (
            (self.x, -4, 4),
            (self.y, -4, 4),
            (self.scale, 0.01, 8),
            (self.rotation, -360, 360),
            (self.opacity, 0, 1),
            (self.crop_left, 0, 0.99),
            (self.crop_top, 0, 0.99),
            (self.crop_right, 0, 0.99),
            (self.crop_bottom, 0, 0.99),
            (self.brightness, -1, 1),
            (self.saturation, 0, 3),
            (self.contrast, 0, 3),
            (self.blur, 0, 100),
        )
        if any(not low <= value <= high for value, low, high in ranges):
            raise ValueError("映像調整の値が範囲外です")
        if (
            self.crop_left + self.crop_right >= 1
            or self.crop_top + self.crop_bottom >= 1
        ):
            raise ValueError("クロップ後に映像が残る範囲を指定してください")


@dataclass(frozen=True)
class TextStyle:
    font_size: int = 64
    color: str = "#FFFFFF"
    outline_color: str = "#000000"
    outline_width: int = 2
    background_color: str = "transparent"
    font_family: str = "sans-serif"

    def __post_init__(self) -> None:
        colors = [self.color, self.outline_color]
        if self.background_color != "transparent":
            colors.append(self.background_color)
        if any(
            not re.fullmatch(r"#[0-9a-fA-F]{6}", color) for color in colors
        ):
            raise ValueError("テキストの色を確認してください")
        if (
            not 1 <= self.font_size <= 1000
            or not 0 <= self.outline_width <= 100
        ):
            raise ValueError("テキストのサイズを確認してください")


@dataclass(frozen=True)
class ClipKeyframe:
    frame: int
    property: KeyframeProperty
    value: float

    def __post_init__(self) -> None:
        ranges = {
            "x": (-4, 4),
            "y": (-4, 4),
            "scale": (0.01, 8),
            "opacity": (0, 1),
            "volume": (0, 4),
        }
        low, high = ranges[self.property]
        if self.frame < 0 or not low <= self.value <= high:
            raise ValueError("キーフレームの位置と値を確認してください")


@dataclass(frozen=True)
class SpeedSegment:
    duration_frames: int
    speed: float

    def __post_init__(self) -> None:
        if self.duration_frames <= 0 or not _valid_speed(self.speed):
            raise ValueError("速度と区間の長さを確認してください")


def _valid_speed(speed: float) -> bool:
    return math.isfinite(speed) and (speed == 0 or 0.05 <= abs(speed) <= 32)


@dataclass(frozen=True)
class ClipTransition:
    kind: TransitionKind
    duration_frames: int

    def __post_init__(self) -> None:
        if self.duration_frames <= 0:
            raise ValueError("トランジションの長さを確認してください")


@dataclass(frozen=True)
class TimelineClip:
    id: str
    name: str
    kind: ClipKind
    start_frame: int
    duration_frames: int
    asset_id: str | None = None
    source_frame: int = 0
    speed: float = 1.0
    speed_segments: tuple[SpeedSegment, ...] = ()
    text: str = ""
    style: TextStyle = field(default_factory=TextStyle)
    transform: ClipTransform = field(default_factory=ClipTransform)
    volume: float = 1.0
    muted: bool = False
    fade_in_frames: int = 0
    fade_out_frames: int = 0
    keyframes: tuple[ClipKeyframe, ...] = ()
    transition: ClipTransition | None = None
    group_id: str | None = None

    @property
    def end_frame(self) -> int:
        return self.start_frame + self.duration_frames

    def __post_init__(self) -> None:
        if (
            self.start_frame < 0
            or self.duration_frames <= 0
            or self.source_frame < 0
        ):
            raise ValueError("クリップの位置と長さを確認してください")
        if self.kind != "text" and not self.asset_id:
            raise ValueError("クリップに素材を指定してください")
        if not _valid_speed(self.speed) or not 0 <= self.volume <= 4:
            raise ValueError("クリップの速度と音量を確認してください")
        if (
            self.speed_segments
            and sum(segment.duration_frames for segment in self.speed_segments)
            != self.duration_frames
        ):
            raise ValueError(
                "速度区間の合計をクリップの長さに合わせてください"
            )
        if (
            min(self.fade_in_frames, self.fade_out_frames) < 0
            or self.fade_in_frames + self.fade_out_frames
            > self.duration_frames
        ):
            raise ValueError("フェードの長さを確認してください")
        positions = {(key.frame, key.property) for key in self.keyframes}
        if len(positions) != len(self.keyframes) or any(
            key.frame >= self.duration_frames for key in self.keyframes
        ):
            raise ValueError("キーフレームの重複と位置を確認してください")


@dataclass(frozen=True)
class TimelineTrack:
    id: str
    name: str
    kind: TrackKind
    clips: tuple[TimelineClip, ...] = ()
    muted: bool = False
    hidden: bool = False
    locked: bool = False

    def __post_init__(self) -> None:
        if any(
            (clip.kind == "audio") != (self.kind == "audio")
            for clip in self.clips
        ):
            raise ValueError("素材に合った種類のトラックを選んでください")
        previous: TimelineClip | None = None
        for clip in sorted(self.clips, key=lambda item: item.start_frame):
            overlap = (
                max(0, previous.end_frame - clip.start_frame)
                if previous
                else 0
            )
            transition_length = (
                clip.transition.duration_frames if clip.transition else 0
            )
            if overlap != transition_length or overlap >= clip.duration_frames:
                raise ValueError(
                    "同じトラックの重なりをトランジションの長さに合わせてください"
                )
            previous = clip


@dataclass(frozen=True)
class TimelineCaption:
    id: str
    start_frame: int
    end_frame: int
    text: str
    clip_id: str | None = None

    def __post_init__(self) -> None:
        if not 0 <= self.start_frame < self.end_frame:
            raise ValueError("字幕の開始と終了を確認してください")


@dataclass(frozen=True)
class TimelineMarker:
    id: str
    frame: int
    name: str

    def __post_init__(self) -> None:
        if self.frame < 0 or not 1 <= len(self.name.strip()) <= 120:
            raise ValueError("マーカーの位置と名前を確認してください")


@dataclass(frozen=True)
class Timeline:
    fps: int = 60
    width: int = 1920
    height: int = 1080
    tracks: tuple[TimelineTrack, ...] = ()
    captions: tuple[TimelineCaption, ...] = ()
    markers: tuple[TimelineMarker, ...] = ()

    @property
    def duration_frames(self) -> int:
        return max(
            (clip.end_frame for track in self.tracks for clip in track.clips),
            default=0,
        )

    @property
    def asset_ids(self) -> set[str]:
        return {
            clip.asset_id
            for track in self.tracks
            for clip in track.clips
            if clip.asset_id is not None
        }

    def __post_init__(self) -> None:
        if not 1 <= self.fps <= 120 or not all(
            2 <= value <= 7680 and value % 2 == 0
            for value in (self.width, self.height)
        ):
            raise ValueError("解像度とフレームレートを確認してください")
        tracks = [track.id for track in self.tracks]
        clips = [clip.id for track in self.tracks for clip in track.clips]
        captions = [caption.id for caption in self.captions]
        markers = [marker.id for marker in self.markers]
        if any(
            len(ids) != len(set(ids))
            for ids in (tracks, clips, captions, markers)
        ):
            raise ValueError("タイムライン要素のIDが重複しています")
