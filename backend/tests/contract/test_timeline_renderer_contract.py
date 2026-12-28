"""実 FFmpeg を通したタイムライン合成の契約。"""

import json
import array
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Literal
from unittest.mock import MagicMock

import pytest
from PIL import Image

from splat_replay.domain.models.editing_timeline import (
    ClipTransform,
    ClipTransition,
    ClipKeyframe,
    TextStyle,
    SpeedSegment,
    Timeline,
    TimelineClip,
    TimelineCaption,
    TimelineTrack,
    TransitionKind,
)
from splat_replay.infrastructure.adapters.video.timeline_renderer import (
    FfmpegTimelineRenderer,
    TimelineRenderError,
)

pytestmark = pytest.mark.contract


def _binary(name: str) -> str:
    executable = shutil.which(name)
    if executable is None:
        pytest.skip(f"{name} が必要です")
    assert executable is not None
    return executable


def _run(*args: str) -> bytes:
    return subprocess.run(
        args, check=True, capture_output=True, timeout=30
    ).stdout


@pytest.mark.asyncio
async def test_composites_video_tracks_and_audio_into_mp4(
    tmp_path: Path,
) -> None:
    ffmpeg = _binary("ffmpeg")
    ffprobe = _binary("ffprobe")
    source = tmp_path / "red.mkv"
    overlay = tmp_path / "blue.mkv"
    for path, color in ((source, "red"), (overlay, "blue")):
        _run(
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color={color}:size=32x32:rate=10:duration=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "ffv1",
            "-c:a",
            "pcm_s16le",
            str(path),
        )
    first = TimelineClip("a", "red", "video", 0, 10, "red")
    second = TimelineClip(
        "b", "blue", "video", 5, 5, "blue", transform=ClipTransform(scale=0.5)
    )
    timeline = Timeline(
        10,
        32,
        32,
        (
            TimelineTrack("a", "red", "video", (first,)),
            TimelineTrack("b", "blue", "video", (second,), muted=True),
        ),
    )
    output = tmp_path / "output.mp4"
    await FfmpegTimelineRenderer(MagicMock()).render(
        timeline, {"red": source, "blue": overlay}, output
    )
    probe = json.loads(
        _run(
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "stream=codec_type,nb_frames",
            "-of",
            "json",
            str(output),
        )
    )
    assert {s["codec_type"] for s in probe["streams"]} == {"video", "audio"}
    assert (
        next(
            s["nb_frames"]
            for s in probe["streams"]
            if s["codec_type"] == "video"
        )
        == "10"
    )
    raw = _run(
        ffmpeg,
        "-v",
        "error",
        "-ss",
        "0.7",
        "-i",
        str(output),
        "-frames:v",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    )
    center = raw[(16 * 32 + 16) * 3 : (16 * 32 + 16) * 3 + 3]
    edge = raw[(2 * 32 + 2) * 3 : (2 * 32 + 2) * 3 + 3]
    assert center[2] > center[0]
    assert edge[0] > edge[2]


@pytest.mark.asyncio
async def test_failure_preserves_existing_output(tmp_path: Path) -> None:
    _binary("ffmpeg")
    _binary("ffprobe")
    source = tmp_path / "invalid.mp4"
    source.write_bytes(b"invalid")
    output = tmp_path / "output.mp4"
    output.write_bytes(b"existing")
    clip = TimelineClip("a", "invalid", "video", 0, 10, "source")
    timeline = Timeline(
        10, 32, 32, (TimelineTrack("t", "track", "video", (clip,)),)
    )
    with pytest.raises(TimelineRenderError):
        await FfmpegTimelineRenderer(MagicMock()).render(
            timeline, {"source": source}, output
        )
    assert output.read_bytes() == b"existing"
    assert list(tmp_path.glob("*.partial.mp4")) == []


@pytest.mark.asyncio
async def test_text_and_caption_are_composited_on_video(
    tmp_path: Path,
) -> None:
    ffmpeg = _binary("ffmpeg")
    _binary("ffprobe")
    source = tmp_path / "source.mkv"
    _run(
        ffmpeg,
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=red:size=128x128:rate=10:duration=1",
        "-c:v",
        "ffv1",
        str(source),
    )
    clip = TimelineClip("a", "video", "video", 0, 10, "source")
    text = TimelineClip(
        "b",
        "text",
        "text",
        0,
        10,
        text="A",
        style=TextStyle(font_size=30, outline_width=0),
    )
    timeline = Timeline(
        10,
        128,
        128,
        (
            TimelineTrack("v", "video", "video", (clip,)),
            TimelineTrack("t", "text", "video", (text,)),
        ),
        (TimelineCaption("c", 0, 10, "字幕"),),
    )
    output = tmp_path / "output.mp4"
    await FfmpegTimelineRenderer(MagicMock()).render(
        timeline, {"source": source}, output, burn_captions=True
    )
    raw = _run(
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(output),
        "-frames:v",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    )

    def is_white(x: int, y: int) -> bool:
        pixel = raw[(y * 128 + x) * 3 : (y * 128 + x) * 3 + 3]
        return min(pixel) > 150

    assert any(is_white(x, y) for y in range(45, 80) for x in range(45, 80))
    assert any(is_white(x, y) for y in range(100, 125) for x in range(30, 98))
    assert raw[0] > 150 and raw[1] < 80


@pytest.mark.asyncio
async def test_speed_segments_reverse_hold_and_forward_frames(
    tmp_path: Path,
) -> None:
    ffmpeg = _binary("ffmpeg")
    _binary("ffprobe")
    for index, color in enumerate(("red", "green", "blue", "yellow")):
        Image.new("RGB", (32, 32), color).save(tmp_path / f"{index}.png")
    source = tmp_path / "source.mkv"
    _run(
        ffmpeg,
        "-v",
        "error",
        "-framerate",
        "4",
        "-i",
        str(tmp_path / "%d.png"),
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:duration=1",
        "-c:v",
        "ffv1",
        "-c:a",
        "pcm_s16le",
        str(source),
    )
    clip = TimelineClip(
        "a",
        "video",
        "video",
        0,
        6,
        "source",
        source_frame=3,
        speed_segments=(
            SpeedSegment(2, -1),
            SpeedSegment(2, 0),
            SpeedSegment(2, 1),
        ),
    )
    timeline = Timeline(
        4, 32, 32, (TimelineTrack("t", "video", "video", (clip,)),)
    )
    output = tmp_path / "output.mp4"
    await FfmpegTimelineRenderer(MagicMock()).render(
        timeline, {"source": source}, output
    )
    raw = _run(
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(output),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    )
    size = 32 * 32 * 3
    assert len(raw) == 6 * size
    pixels = [raw[i * size : i * size + 3] for i in range(6)]
    assert pixels[0][0] > 150 and pixels[0][1] > 150
    assert pixels[1][2] > 150
    assert all(p[1] > p[0] and p[1] > p[2] for p in pixels[2:5])
    assert pixels[5][2] > 150
    pcm = _run(
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(output),
        "-map",
        "0:a:0",
        "-f",
        "s16le",
        "-ac",
        "2",
        "-ar",
        "48000",
        "-",
    )
    samples = array.array("h", pcm)

    def amplitude(start: float, end: float) -> float:
        values = samples[round(start * 96000) : round(end * 96000)]
        return sum(abs(value) for value in values) / len(values)

    assert amplitude(0.1, 0.4) > 100
    assert amplitude(0.65, 0.85) < 20
    assert amplitude(1.1, 1.35) > 100


@pytest.mark.asyncio
async def test_dissolve_blends_overlapping_clips(tmp_path: Path) -> None:
    ffmpeg = _binary("ffmpeg")
    _binary("ffprobe")
    for name in ("red", "blue"):
        _run(
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color={name}:size=32x32:rate=4:duration=2",
            "-c:v",
            "ffv1",
            str(tmp_path / f"{name}.mkv"),
        )
    red = TimelineClip("a", "red", "video", 0, 6, "red")
    blue = TimelineClip(
        "b",
        "blue",
        "video",
        4,
        4,
        "blue",
        transition=ClipTransition("dissolve", 2),
    )
    timeline = Timeline(
        4, 32, 32, (TimelineTrack("t", "video", "video", (blue, red)),)
    )
    output = tmp_path / "output.mp4"
    await FfmpegTimelineRenderer(MagicMock()).render(
        timeline,
        {name: tmp_path / f"{name}.mkv" for name in ("red", "blue")},
        output,
    )
    raw = _run(
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(output),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    )
    size = 32 * 32 * 3
    pixels = [raw[i * size : i * size + 3] for i in range(8)]
    assert pixels[4][0] > pixels[4][2]
    assert pixels[5][0] > 50 and pixels[5][2] > 50
    assert pixels[6][2] > pixels[6][0]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["fade", "wipe_left", "wipe_right"])
async def test_other_transitions_change_the_expected_pixels(
    tmp_path: Path, kind: TransitionKind
) -> None:
    ffmpeg = _binary("ffmpeg")
    _binary("ffprobe")
    for name in ("red", "blue"):
        _run(
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color={name}:size=32x32:rate=8:duration=2",
            "-c:v",
            "ffv1",
            str(tmp_path / f"{name}.mkv"),
        )
    red = TimelineClip("a", "red", "video", 0, 8, "red")
    blue = TimelineClip(
        "b", "blue", "video", 4, 8, "blue", transition=ClipTransition(kind, 4)
    )
    timeline = Timeline(
        8, 32, 32, (TimelineTrack("t", "video", "video", (red, blue)),)
    )
    output = tmp_path / "output.mp4"
    await FfmpegTimelineRenderer(MagicMock()).render(
        timeline,
        {name: tmp_path / f"{name}.mkv" for name in ("red", "blue")},
        output,
    )
    raw = _run(
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(output),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    )

    def pixel(frame: int, x: int) -> bytes:
        offset = ((frame * 32 * 32) + 16 * 32 + x) * 3
        return raw[offset : offset + 3]

    left, right = pixel(6, 4), pixel(6, 27)
    if kind == "fade":
        assert max(left) < 30 and max(right) < 30
    elif kind == "wipe_left":
        assert left[0] > left[2] and right[2] > right[0]
    else:
        assert left[2] > left[0] and right[0] > right[2]


@pytest.mark.asyncio
async def test_keyframes_animate_placement_scale_opacity_and_volume(
    tmp_path: Path,
) -> None:
    ffmpeg = _binary("ffmpeg")
    _binary("ffprobe")
    for name, size in (("red", 64), ("blue", 32)):
        _run(
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color={name}:size={size}x{size}:rate=8:duration=1",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-c:v",
            "ffv1",
            "-c:a",
            "pcm_s16le",
            str(tmp_path / f"{name}.mkv"),
        )
    red = TimelineClip("a", "red", "video", 0, 8, "red", muted=True)
    keys = (
        ClipKeyframe(4, "x", 0.25),
        ClipKeyframe(4, "scale", 1.0),
        ClipKeyframe(4, "opacity", 1.0),
        ClipKeyframe(4, "volume", 1.0),
    )
    blue = TimelineClip(
        "b",
        "blue",
        "video",
        0,
        8,
        "blue",
        transform=ClipTransform(scale=0.5, opacity=0.0),
        volume=0,
        keyframes=keys,
    )
    timeline = Timeline(
        8,
        64,
        64,
        (
            TimelineTrack("r", "red", "video", (red,)),
            TimelineTrack("b", "blue", "video", (blue,)),
        ),
    )
    output = tmp_path / "output.mp4"
    await FfmpegTimelineRenderer(MagicMock()).render(
        timeline,
        {name: tmp_path / f"{name}.mkv" for name in ("red", "blue")},
        output,
    )
    raw = _run(
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(output),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    )

    def pixel(frame: int, x: int, y: int = 32) -> bytes:
        offset = ((frame * 64 * 64) + y * 64 + x) * 3
        return raw[offset : offset + 3]

    assert pixel(0, 32)[0] > pixel(0, 32)[2]
    assert pixel(4, 48)[2] > pixel(4, 48)[0]
    assert pixel(4, 20)[0] > pixel(4, 20)[2]
    pcm = _run(
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(output),
        "-map",
        "0:a:0",
        "-f",
        "s16le",
        "-ac",
        "2",
        "-ar",
        "48000",
        "-",
    )
    samples = array.array("h", pcm)
    early = samples[0 : round(0.1 * 96000)]
    late = samples[round(0.7 * 96000) : round(0.8 * 96000)]
    assert sum(abs(s) for s in late) > 3 * sum(abs(s) for s in early)


@pytest.mark.asyncio
async def test_cancelled_export_preserves_existing_output(
    tmp_path: Path,
) -> None:
    ffmpeg = _binary("ffmpeg")
    _binary("ffprobe")
    source = tmp_path / "source.mkv"
    _run(
        ffmpeg,
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=red:size=32x32:rate=10:duration=1",
        "-c:v",
        "ffv1",
        str(source),
    )
    output = tmp_path / "output.mp4"
    output.write_bytes(b"existing")
    clip = TimelineClip("a", "video", "video", 0, 10, "source")
    timeline = Timeline(
        10, 32, 32, (TimelineTrack("t", "track", "video", (clip,)),)
    )
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(TimelineRenderError, match="キャンセル"):
        await FfmpegTimelineRenderer(MagicMock()).render(
            timeline, {"source": source}, output, cancel_event=cancelled
        )
    assert output.read_bytes() == b"existing"
    assert list(tmp_path.glob("*.partial.mp4")) == []


@pytest.mark.asyncio
async def test_out_of_range_source_is_rejected_without_replacing_output(
    tmp_path: Path,
) -> None:
    ffmpeg = _binary("ffmpeg")
    _binary("ffprobe")
    source = tmp_path / "source.mkv"
    _run(
        ffmpeg,
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=red:size=32x32:rate=10:duration=1",
        "-c:v",
        "ffv1",
        str(source),
    )
    output = tmp_path / "output.mp4"
    output.write_bytes(b"existing")
    clip = TimelineClip("a", "video", "video", 0, 11, "source")
    timeline = Timeline(
        10, 32, 32, (TimelineTrack("t", "video", "video", (clip,)),)
    )
    with pytest.raises(TimelineRenderError, match="終端"):
        await FfmpegTimelineRenderer(MagicMock()).render(
            timeline, {"source": source}, output
        )
    assert output.read_bytes() == b"existing"


@pytest.mark.asyncio
async def test_oversized_reverse_is_rejected_without_replacing_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ffmpeg = _binary("ffmpeg")
    _binary("ffprobe")
    source = tmp_path / "source.mkv"
    _run(
        ffmpeg,
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=red:size=32x32:rate=10:duration=1",
        "-c:v",
        "ffv1",
        str(source),
    )
    output = tmp_path / "output.mp4"
    output.write_bytes(b"existing")
    clip = TimelineClip(
        "a", "video", "video", 0, 10, "source", source_frame=9, speed=-1
    )
    timeline = Timeline(
        10, 32, 32, (TimelineTrack("t", "video", "video", (clip,)),)
    )
    monkeypatch.setattr(
        "splat_replay.infrastructure.adapters.video.timeline_renderer._MAX_REVERSE_BUFFER_BYTES",
        1000,
    )
    with pytest.raises(TimelineRenderError, match="逆再生区間"):
        await FfmpegTimelineRenderer(MagicMock()).render(
            timeline, {"source": source}, output
        )
    assert output.read_bytes() == b"existing"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["image", "video"])
@pytest.mark.parametrize("fit_canvas", [False, True])
async def test_canvas_fit_preserves_default_and_fills_same_aspect(
    tmp_path: Path, kind: Literal["image", "video"], fit_canvas: bool
) -> None:
    ffmpeg = _binary("ffmpeg")
    _binary("ffprobe")
    if kind == "image":
        source = tmp_path / "red.png"
        Image.new("RGB", (32, 18), "red").save(source)
    else:
        source = tmp_path / "red.mkv"
        _run(
            ffmpeg,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=red:size=32x18:rate=10:duration=1",
            "-c:v",
            "ffv1",
            str(source),
        )
    transform = ClipTransform(fit_canvas=fit_canvas)
    clip = TimelineClip(
        "a", "素材", kind, 0, 10, "source", transform=transform
    )
    timeline = Timeline(
        10, 64, 36, (TimelineTrack("t", "映像", "video", (clip,)),)
    )
    output = tmp_path / "output.mp4"
    await FfmpegTimelineRenderer(MagicMock()).render(
        timeline, {"source": source}, output
    )
    raw = _run(
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(output),
        "-frames:v",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    )
    edge = raw[(18 * 64 + 4) * 3 : (18 * 64 + 4) * 3 + 3]
    center = raw[(18 * 64 + 32) * 3 : (18 * 64 + 32) * 3 + 3]
    assert center[0] > 150
    if fit_canvas:
        assert edge[0] > 150
    else:
        assert max(edge) < 30


@pytest.mark.asyncio
async def test_canvas_fit_multiplies_animated_scale(tmp_path: Path) -> None:
    ffmpeg = _binary("ffmpeg")
    _binary("ffprobe")
    source = tmp_path / "red.png"
    Image.new("RGB", (32, 18), "red").save(source)
    clip = TimelineClip(
        "a",
        "素材",
        "image",
        0,
        10,
        "source",
        transform=ClipTransform(scale=0.5, fit_canvas=True),
        keyframes=(ClipKeyframe(4, "scale", 1),),
    )
    timeline = Timeline(
        10, 64, 36, (TimelineTrack("t", "映像", "video", (clip,)),)
    )
    output = tmp_path / "output.mp4"
    await FfmpegTimelineRenderer(MagicMock()).render(
        timeline, {"source": source}, output
    )
    raw = _run(
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(output),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    )
    size = 64 * 36 * 3

    def edge(frame: int) -> bytes:
        offset = frame * size + (18 * 64 + 4) * 3
        return raw[offset : offset + 3]

    assert max(edge(0)) < 30
    assert edge(4)[0] > 150


@pytest.mark.asyncio
async def test_canvas_fit_preserves_different_aspect_ratio(
    tmp_path: Path,
) -> None:
    ffmpeg = _binary("ffmpeg")
    _binary("ffprobe")
    source = tmp_path / "portrait.png"
    Image.new("RGB", (16, 32), "red").save(source)
    clip = TimelineClip(
        "a",
        "素材",
        "image",
        0,
        10,
        "source",
        transform=ClipTransform(fit_canvas=True),
    )
    timeline = Timeline(
        10, 64, 36, (TimelineTrack("t", "映像", "video", (clip,)),)
    )
    output = tmp_path / "output.mp4"
    await FfmpegTimelineRenderer(MagicMock()).render(
        timeline, {"source": source}, output
    )
    raw = _run(
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(output),
        "-frames:v",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    )

    def pixel(x: int, y: int) -> bytes:
        start = (y * 64 + x) * 3
        return raw[start : start + 3]

    assert pixel(32, 2)[0] > 150
    assert pixel(32, 33)[0] > 150
    assert max(pixel(4, 18)) < 30
    assert max(pixel(60, 18)) < 30


@pytest.mark.asyncio
async def test_rotation_with_animated_scale_preserves_full_shape(
    tmp_path: Path,
) -> None:
    ffmpeg = _binary("ffmpeg")
    _binary("ffprobe")
    source = tmp_path / "red.png"
    Image.new("RGB", (32, 18), "red").save(source)
    clip = TimelineClip(
        "a",
        "素材",
        "image",
        0,
        10,
        "source",
        transform=ClipTransform(scale=0.5, rotation=90),
        keyframes=(ClipKeyframe(4, "scale", 1),),
    )
    timeline = Timeline(
        10, 64, 36, (TimelineTrack("t", "映像", "video", (clip,)),)
    )
    output = tmp_path / "output.mp4"
    await FfmpegTimelineRenderer(MagicMock()).render(
        timeline, {"source": source}, output
    )
    raw = _run(
        ffmpeg,
        "-v",
        "error",
        "-i",
        str(output),
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-",
    )
    size = 64 * 36 * 3

    def pixel(frame: int, x: int, y: int) -> bytes:
        start = frame * size + (y * 64 + x) * 3
        return raw[start : start + 3]

    assert max(pixel(0, 32, 5)) < 30
    assert pixel(4, 32, 5)[0] > 150
    assert max(pixel(4, 20, 18)) < 30
