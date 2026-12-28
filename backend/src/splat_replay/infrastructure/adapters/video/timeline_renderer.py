"""タイムラインを FFmpeg で MP4 に合成する。"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Callable, Mapping

from structlog.stdlib import BoundLogger

from splat_replay.application.interfaces.editing_timeline import (
    TimelineRenderer,
)
from splat_replay.domain.models.editing_timeline import (
    ClipTransform,
    TextStyle,
    Timeline,
    TimelineClip,
    TimelineTrack,
)
from splat_replay.infrastructure.adapters.video.timeline_text import (
    render_text_image,
)
from splat_replay.infrastructure.adapters.video.timeline_keyframes import (
    keyframe_expression,
)
from splat_replay.infrastructure.adapters.video.timeline_speed import (
    audio_speed_filters,
    speed_segments,
    video_speed_filters,
)


class TimelineRenderError(RuntimeError):
    """合成できないタイムラインまたは FFmpeg の実行失敗。"""


_MAX_REVERSE_BUFFER_BYTES = 512 * 1024 * 1024


class FfmpegTimelineRenderer(TimelineRenderer):
    """既存出力を保護しながら FFmpeg を別プロセスで実行する。"""

    def __init__(self, logger: BoundLogger) -> None:
        self._logger = logger

    async def render(
        self,
        timeline: Timeline,
        sources: Mapping[str, Path],
        target: Path,
        *,
        crf: int = 20,
        burn_captions: bool = False,
        on_progress: Callable[[int], None] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        stop = threading.Event()
        loop = asyncio.get_running_loop()
        progress = (
            (lambda value: loop.call_soon_threadsafe(on_progress, value))
            if on_progress is not None
            else None
        )
        task = asyncio.create_task(
            asyncio.to_thread(
                self._render,
                timeline,
                sources,
                target,
                crf,
                burn_captions,
                progress,
                cancel_event,
                stop,
            )
        )
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            stop.set()
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await task
            raise

    def _render(
        self,
        timeline: Timeline,
        sources: Mapping[str, Path],
        target: Path,
        crf: int,
        burn_captions: bool,
        on_progress: Callable[[int], None] | None,
        cancel_event: threading.Event | None,
        stop: threading.Event,
    ) -> None:
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        if not ffmpeg or not ffprobe:
            raise TimelineRenderError("FFmpeg と FFprobe が必要です")
        if timeline.width <= 0 or timeline.height <= 0 or timeline.fps <= 0:
            raise TimelineRenderError(
                "出力サイズまたはフレームレートが不正です"
            )
        if timeline.width % 2 or timeline.height % 2 or not 0 <= crf <= 51:
            raise TimelineRenderError(
                "出力サイズは偶数、CRF は 0〜51 にしてください"
            )
        duration = max(
            (
                clip.start_frame + clip.duration_frames
                for track in timeline.tracks
                for clip in track.clips
            ),
            default=0,
        )
        if duration <= 0:
            raise TimelineRenderError("タイムラインにクリップがありません")
        target = target.resolve()
        if any(target == path.resolve() for path in sources.values()):
            raise TimelineRenderError("入力ファイルを出力先に指定できません")
        if target.suffix.lower() != ".mp4":
            raise TimelineRenderError("出力形式は MP4 のみ対応しています")
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(
            f".{target.stem}.{uuid.uuid4().hex}.partial.mp4"
        )
        temporary = tempfile.TemporaryDirectory(prefix="splat-timeline-")
        try:
            command = [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-y",
            ]
            filters = [
                f"color=c=black:s={timeline.width}x{timeline.height}:r={timeline.fps}:d={duration / timeline.fps:.9f},format=rgba[base0]"
            ]
            audio: list[str] = []
            input_index = 0
            visual_index = 0
            reverse_bytes = 0
            tracks = list(timeline.tracks)
            if burn_captions:
                for caption in timeline.captions:
                    if not caption.text:
                        continue
                    caption_clip = TimelineClip(
                        id=caption.id,
                        name="字幕",
                        kind="text",
                        start_frame=caption.start_frame,
                        duration_frames=caption.end_frame
                        - caption.start_frame,
                        text=caption.text,
                        style=TextStyle(
                            font_size=max(12, round(timeline.height * 0.045))
                        ),
                        transform=ClipTransform(y=0.38),
                    )
                    tracks.append(
                        TimelineTrack(
                            id=caption.id,
                            name="字幕",
                            kind="video",
                            clips=(caption_clip,),
                        )
                    )
            for track in tracks:
                ordered = sorted(
                    track.clips, key=lambda item: item.start_frame
                )
                outgoing_fades = {
                    previous.id: current.transition
                    for previous, current in zip(ordered, ordered[1:])
                    if current.transition
                }
                for clip in ordered:
                    self._validate_clip(clip)
                    if clip.kind == "text":
                        source = (
                            Path(temporary.name) / f"text-{input_index}.png"
                        )
                        try:
                            render_text_image(clip.text, clip.style, source)
                        except ValueError as exc:
                            raise TimelineRenderError(str(exc)) from exc
                        streams = {"video"}
                        source_durations: dict[str, float | None] = {}
                        source_width = source_height = 0
                    else:
                        if (
                            clip.asset_id is None
                            or clip.asset_id not in sources
                        ):
                            raise TimelineRenderError(
                                f"素材が見つかりません: {clip.asset_id}"
                            )
                        source = sources[clip.asset_id].resolve()
                        if not source.is_file():
                            raise TimelineRenderError(
                                f"素材が見つかりません: {source}"
                            )
                        (
                            streams,
                            source_durations,
                            source_width,
                            source_height,
                        ) = self._probe(ffprobe, source, cancel_event, stop)
                    if clip.kind != "audio" and "video" not in streams:
                        raise TimelineRenderError(
                            f"映像ストリームがありません: {source}"
                        )
                    if clip.kind == "audio" and "audio" not in streams:
                        raise TimelineRenderError(
                            f"音声ストリームがありません: {source}"
                        )
                    if clip.kind in ("image", "text"):
                        command.extend(
                            ["-loop", "1", "-framerate", str(timeline.fps)]
                        )
                    command.extend(
                        ["-protocol_whitelist", "file,pipe", "-i", str(source)]
                    )
                    start = clip.start_frame / timeline.fps
                    length = clip.duration_frames / timeline.fps
                    try:
                        segments = speed_segments(clip, timeline.fps)
                    except ValueError as exc:
                        raise TimelineRenderError(str(exc)) from exc
                    if clip.kind not in ("image", "text"):
                        required = (
                            {"audio"} if clip.kind == "audio" else {"video"}
                        )
                        if (
                            "audio" in streams
                            and not track.muted
                            and not clip.muted
                        ):
                            required.add("audio")
                        for kind in required:
                            source_duration = source_durations.get(kind)
                            if source_duration is None:
                                raise TimelineRenderError(
                                    "素材の長さを確認できません"
                                )
                            if any(
                                end > source_duration + 0.5 / timeline.fps
                                for _, end, _, _ in segments
                            ):
                                raise TimelineRenderError(
                                    "クリップの範囲が素材の終端を超えています"
                                )
                        for low, high, _, speed in segments:
                            if speed < 0:
                                if clip.kind == "video":
                                    if source_width <= 0 or source_height <= 0:
                                        raise TimelineRenderError(
                                            "逆再生する素材の解像度を確認できません"
                                        )
                                    reverse_bytes += (
                                        math.ceil(
                                            (high - low) * timeline.fps + 1
                                        )
                                        * source_width
                                        * source_height
                                        * 4
                                    )
                                if (
                                    "audio" in streams
                                    and not track.muted
                                    and not clip.muted
                                ):
                                    reverse_bytes += math.ceil(
                                        (high - low) * 48000 * 8
                                    )
                        if reverse_bytes > _MAX_REVERSE_BUFFER_BYTES:
                            raise TimelineRenderError(
                                "逆再生区間が長すぎます。区間を短くしてください"
                            )
                    if (
                        track.kind == "video"
                        and not track.hidden
                        and clip.kind != "audio"
                    ):
                        transform = clip.transform
                        crop_w = 1 - transform.crop_left - transform.crop_right
                        crop_h = 1 - transform.crop_top - transform.crop_bottom
                        v = f"v{input_index}"
                        prepared = video_speed_filters(
                            input_index, segments, timeline.fps, filters
                        )
                        frame = f"t*{timeline.fps}"
                        scale = keyframe_expression(
                            clip.keyframes, "scale", transform.scale, frame
                        )
                        fit = (
                            f"min({timeline.width}/iw,{timeline.height}/ih)"
                            if transform.fit_canvas
                            else "1"
                        )
                        opacity = keyframe_expression(
                            clip.keyframes,
                            "opacity",
                            transform.opacity,
                            f"T*{timeline.fps}",
                        )
                        position_x = keyframe_expression(
                            clip.keyframes,
                            "x",
                            transform.x,
                            f"(t-{start:.9f})*{timeline.fps}",
                        )
                        position_y = keyframe_expression(
                            clip.keyframes,
                            "y",
                            transform.y,
                            f"(t-{start:.9f})*{timeline.fps}",
                        )
                        if any(
                            key.property == "opacity" for key in clip.keyframes
                        ):
                            alpha_filter = f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='alpha(X,Y)*({opacity})',"
                        else:
                            alpha_filter = f"colorchannelmixer=aa={transform.opacity:.9f},"
                        transition_filter = ""
                        overlay_start = start
                        if clip.transition:
                            transition_seconds = (
                                clip.transition.duration_frames / timeline.fps
                            )
                            if clip.transition.kind == "dissolve":
                                transition_filter = f"fade=t=in:st=0:d={transition_seconds:.9f}:alpha=1,"
                            elif clip.transition.kind == "fade":
                                overlay_start += transition_seconds / 2
                                transition_filter = f"fade=t=in:st={transition_seconds / 2:.9f}:d={transition_seconds / 2:.9f}:color=black,"
                            else:
                                progress = f"min(1,T/{transition_seconds:.9f})"
                                predicate = (
                                    f"gte(X,W*(1-{progress}))"
                                    if clip.transition.kind == "wipe_left"
                                    else f"lt(X,W*{progress})"
                                )
                                transition_filter = f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='alpha(X,Y)*{predicate}',"
                        outgoing = outgoing_fades.get(clip.id)
                        if outgoing and outgoing.kind == "fade":
                            half = outgoing.duration_frames / timeline.fps / 2
                            transition_filter += f"fade=t=out:st={length - 2 * half:.9f}:d={half:.9f}:color=black,"
                        filters.append(
                            f"{prepared}"
                            f"crop=iw*{crop_w:.9f}:ih*{crop_h:.9f}:iw*{transform.crop_left:.9f}:ih*{transform.crop_top:.9f},"
                            f"scale=w='max(1,iw*({fit}))':h='max(1,ih*({fit}))',"
                            f"eq=brightness={transform.brightness:.9f}:saturation={transform.saturation:.9f}:contrast={transform.contrast:.9f},"
                            f"gblur=sigma={max(transform.blur, 0.01):.9f},format=rgba,"
                            f"{alpha_filter}"
                            f"rotate={transform.rotation:.9f}*PI/180:ow=rotw({transform.rotation:.9f}*PI/180):oh=roth({transform.rotation:.9f}*PI/180):c=none,"
                            f"scale=w='max(1,iw*({scale}))':h='max(1,ih*({scale}))':eval=frame,"
                            f"{transition_filter}"
                            f"setpts=PTS+{start:.9f}/TB[{v}]"
                        )
                        next_visual = f"base{visual_index + 1}"
                        filters.append(
                            f"[base{visual_index}][{v}]overlay="
                            f"x='(W-w)/2+({position_x})*W':y='(H-h)/2+({position_y})*H':"
                            f"eof_action=pass:enable='gte(t,{overlay_start:.9f})*lt(t,{start + length:.9f})'[{next_visual}]"
                        )
                        visual_index += 1
                    if (
                        not track.muted
                        and not clip.muted
                        and "audio" in streams
                        and clip.kind != "image"
                    ):
                        a = f"a{input_index}"
                        prepared_audio = audio_speed_filters(
                            input_index, segments, filters
                        )
                        volume = keyframe_expression(
                            clip.keyframes,
                            "volume",
                            clip.volume,
                            f"t*{timeline.fps}",
                        )
                        audio_filters = [
                            f"{prepared_audio}volume='{volume}':eval=frame"
                        ]
                        if clip.fade_in_frames:
                            audio_filters.append(
                                f"afade=t=in:st=0:d={clip.fade_in_frames / timeline.fps:.9f}"
                            )
                        if clip.transition:
                            fade = (
                                clip.transition.duration_frames / timeline.fps
                            )
                            if clip.transition.kind == "fade":
                                audio_filters.append(
                                    f"afade=t=in:st={fade / 2:.9f}:d={fade / 2:.9f}"
                                )
                            else:
                                audio_filters.append(
                                    f"afade=t=in:st=0:d={fade:.9f}"
                                )
                        if clip.fade_out_frames:
                            fade = clip.fade_out_frames / timeline.fps
                            audio_filters.append(
                                f"afade=t=out:st={length - fade:.9f}:d={fade:.9f}"
                            )
                        if clip.id in outgoing_fades:
                            outgoing = outgoing_fades[clip.id]
                            fade = outgoing.duration_frames / timeline.fps
                            fade_length = (
                                fade / 2 if outgoing.kind == "fade" else fade
                            )
                            audio_filters.append(
                                f"afade=t=out:st={length - fade:.9f}:d={fade_length:.9f}"
                            )
                        audio_filters.append(
                            f"adelay={round(start * 48000)}S:all=1[{a}]"
                        )
                        filters.append(",".join(audio_filters))
                        audio.append(f"[{a}]")
                    input_index += 1
            if audio:
                filters.append(
                    f"{''.join(audio)}amix=inputs={len(audio)}:duration=longest:normalize=0[aout]"
                )
            command.extend(
                [
                    "-filter_complex",
                    ";".join(filters),
                    "-map",
                    f"[base{visual_index}]",
                ]
            )
            if audio:
                command.extend(["-map", "[aout]", "-c:a", "aac"])
            else:
                command.append("-an")
            command.extend(
                [
                    "-frames:v",
                    str(duration),
                    "-c:v",
                    "libx264",
                    "-crf",
                    str(crf),
                    "-pix_fmt",
                    "yuv420p",
                    "-movflags",
                    "+faststart",
                    str(partial),
                ]
            )
            if on_progress:
                on_progress(0)
            self._run(command, cancel_event, stop)
            if not partial.is_file() or partial.stat().st_size == 0:
                raise TimelineRenderError(
                    "FFmpeg が空のファイルを出力しました"
                )
            if stop.is_set() or (
                cancel_event is not None and cancel_event.is_set()
            ):
                raise TimelineRenderError("書き出しをキャンセルしました")
            os.replace(partial, target)
            if on_progress:
                on_progress(100)
            self._logger.info(
                "タイムラインを書き出しました", output=str(target)
            )
        except OSError as exc:
            raise TimelineRenderError(
                f"タイムラインの書き出しに失敗しました: {exc}"
            ) from exc
        finally:
            temporary.cleanup()
            with contextlib.suppress(FileNotFoundError):
                partial.unlink()

    @staticmethod
    def _validate_clip(clip: TimelineClip) -> None:
        if (
            clip.start_frame < 0
            or clip.duration_frames <= 0
            or clip.source_frame < 0
        ):
            raise TimelineRenderError("クリップの範囲が不正です")
        if (
            clip.fade_in_frames < 0
            or clip.fade_out_frames < 0
            or max(clip.fade_in_frames, clip.fade_out_frames)
            > clip.duration_frames
        ):
            raise TimelineRenderError("フェードの範囲が不正です")

    @classmethod
    def _probe(
        cls,
        ffprobe: str,
        source: Path,
        cancel_event: threading.Event | None,
        stop: threading.Event,
    ) -> tuple[set[str], dict[str, float | None], int, int]:
        result = cls._run(
            [
                ffprobe,
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-show_entries",
                "stream=codec_type,width,height,duration:format=duration",
                "-of",
                "json",
                str(source),
            ],
            cancel_event,
            stop,
        )
        try:
            data = json.loads(result)
            streams = {stream["codec_type"] for stream in data["streams"]}
            video = next(
                (s for s in data["streams"] if s.get("codec_type") == "video"),
                {},
            )
            duration_value = data.get("format", {}).get("duration")
            durations = {}
            for stream in data["streams"]:
                kind = stream["codec_type"]
                if kind in durations:
                    continue
                value = stream.get("duration")
                if value in (None, "N/A"):
                    value = duration_value
                duration = float(value) if value not in (None, "N/A") else None
                durations[kind] = (
                    duration
                    if duration is not None
                    and math.isfinite(duration)
                    and duration > 0
                    else None
                )
            return (
                streams,
                durations,
                int(video.get("width", 0)),
                int(video.get("height", 0)),
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise TimelineRenderError(
                "素材のストリーム情報を取得できません"
            ) from exc

    @staticmethod
    def _run(
        command: list[str],
        cancel_event: threading.Event | None,
        stop: threading.Event,
    ) -> str:
        with (
            tempfile.TemporaryFile() as stdout,
            tempfile.TemporaryFile() as stderr,
        ):
            process = subprocess.Popen(
                command,
                stdout=stdout,
                stderr=stderr,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            while process.poll() is None:
                if stop.wait(0.1) or (
                    cancel_event is not None and cancel_event.is_set()
                ):
                    process.terminate()
                    try:
                        process.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                    raise TimelineRenderError("書き出しをキャンセルしました")
            stderr.seek(0)
            if process.returncode:
                detail = (
                    stderr.read()
                    .decode("utf-8", errors="replace")[-2000:]
                    .strip()
                )
                raise TimelineRenderError(
                    f"FFmpeg の実行に失敗しました: {detail}"
                )
            stdout.seek(0)
            return stdout.read().decode("utf-8", errors="replace")
