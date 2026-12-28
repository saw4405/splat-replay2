"""タイムライン速度区間を FFmpeg のフィルターに変換する。"""

from __future__ import annotations

from splat_replay.domain.models.editing_timeline import TimelineClip


def speed_segments(
    clip: TimelineClip, fps: int
) -> list[tuple[float, float, float, float]]:
    """各区間の素材の開始・終了秒、出力秒、速度を返す。"""
    position = float(clip.source_frame)
    segments = [(s.duration_frames, s.speed) for s in clip.speed_segments] or [
        (clip.duration_frames, clip.speed)
    ]
    result = []
    for frames, speed in segments:
        if speed < 0:
            low, high = position + speed * (frames - 1), position + 1
        elif speed > 0:
            low, high = position, position + speed * frames
        else:
            low, high = position, position + 1
        if low < 0:
            raise ValueError("逆再生が素材の先頭より前に出ています")
        result.append((low / fps, high / fps, frames / fps, speed))
        position += speed * frames
    return result


def video_speed_filters(
    index: int,
    segments: list[tuple[float, float, float, float]],
    fps: int,
    filters: list[str],
) -> str:
    labels = []
    for n, (start, end, duration, speed) in enumerate(segments):
        label = f"vs{index}_{n}"
        chain = [
            f"[{index}:v:0]fps={fps}",
            f"trim=start={start:.9f}:end={end:.9f}",
            "setpts=PTS-STARTPTS",
        ]
        if speed < 0:
            # reverse は全フレームを保持するため、容量推定と同じ形式に固定する。
            chain.append("format=rgba")
            chain.append("reverse")
        if speed:
            chain.append(f"setpts=PTS/{abs(speed):.9f}")
        else:
            chain.append(f"tpad=stop_mode=clone:stop_duration={duration:.9f}")
        chain.extend(
            [
                f"fps={fps}",
                f"trim=duration={duration:.9f}",
                "setpts=PTS-STARTPTS",
            ]
        )
        filters.append(",".join(chain) + f"[{label}]")
        labels.append(f"[{label}]")
    if len(labels) == 1:
        return labels[0]
    name = f"vc{index}"
    filters.append(f"{''.join(labels)}concat=n={len(labels)}:v=1:a=0[{name}]")
    return f"[{name}]"


def audio_speed_filters(
    index: int,
    segments: list[tuple[float, float, float, float]],
    filters: list[str],
) -> str:
    labels = []
    for n, (start, end, duration, speed) in enumerate(segments):
        label = f"as{index}_{n}"
        if speed == 0:
            chain = [f"anullsrc=r=48000:cl=stereo:d={duration:.9f}"]
        else:
            chain = [
                f"[{index}:a:0]atrim=start={start:.9f}:end={end:.9f}",
                "asetpts=PTS-STARTPTS",
                "aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo",
            ]
            if speed < 0:
                chain.append("areverse")
            tempo = abs(speed)
            while tempo > 2:
                chain.append("atempo=2")
                tempo /= 2
            while tempo < 0.5:
                chain.append("atempo=0.5")
                tempo /= 0.5
            chain.extend(
                [
                    f"atempo={tempo:.9f}",
                    "aformat=sample_rates=48000:channel_layouts=stereo",
                    f"apad=pad_dur={duration:.9f}",
                    f"atrim=duration={duration:.9f}",
                    "asetpts=PTS-STARTPTS",
                ]
            )
        filters.append(",".join(chain) + f"[{label}]")
        labels.append(f"[{label}]")
    if len(labels) == 1:
        return labels[0]
    name = f"ac{index}"
    filters.append(f"{''.join(labels)}concat=n={len(labels)}:v=0:a=1[{name}]")
    return f"[{name}]"
