"""クリップ相対キーフレームを FFmpeg 式へ変換する。"""

from __future__ import annotations

from splat_replay.domain.models.editing_timeline import (
    ClipKeyframe,
    KeyframeProperty,
)


def keyframe_expression(
    keys: tuple[ClipKeyframe, ...],
    name: KeyframeProperty,
    default: float,
    frame: str,
) -> str:
    points = sorted(
        (key.frame, key.value) for key in keys if key.property == name
    )
    if not points:
        return f"{default:.9f}"
    if points[0][0] != 0:
        points.insert(0, (0, default))
    result = f"{points[-1][1]:.9f}"
    for (start, value), (end, next_value) in reversed(
        list(zip(points, points[1:]))
    ):
        linear = f"({value:.9f}+({next_value - value:.9f})*(({frame})-{start})/{end - start})"
        result = f"if(lt(({frame}),{end}),{linear},{result})"
    return result
