"""右上のスペシャルゲージを60fpsで読み、満タン・発動・使い切りの時刻を詰める。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import SpecialCharge

from ..gate import Gate
from ..media import read_frames
from .matching import Array, Image

CENTER = (1777, 121)
_BOX = (1667, 11, 1887, 231)
_LAG = 0.2  # ゲージが減り始めるのは、発動の演出が始まる約0.2秒後
_FPS = 60
_ORANGE = 17  # 使用中の目盛りの色相。チーム色に依らない
_LONGEST = 20.0  # 使い終わりを探す秒数
_BARE = 0.08  # 目盛りが空でも、使用中の色に見える割合

_y, _x = np.mgrid[0:220, 0:220]
_R = np.hypot(_x - 110, _y - 110)
_WHITE_RING = (_R > 60) & (_R < 95)
_TICKS = (_R > 73) & (_R < 84)


@dataclass(frozen=True)
class SpecialMoment:
    full: float
    end: float  # 発動・デス・試合終了の時刻
    how: Literal["use", "death", "down", "end"]
    resumed: bool = False
    empty: float | None = None  # 発動後、最初に目盛りが空になった時刻
    left: tuple[float, ...] = ()  # 発動から1/60秒ごとの残量


@dataclass(frozen=True)
class SpecialReading:
    moments: tuple[SpecialMoment, ...]
    icon: Image  # ゲージ中央の絵のまわり（明るさ）


def gauge_icon(f: Image, pad: int = 0) -> Image:
    """ゲージ中央の絵のまわり。f は全画面。"""
    x, y = CENTER
    area = f[y - 36 - pad : y + 36 + pad, x - 44 - pad : x + 44 + pad]
    return cv2.cvtColor(area, cv2.COLOR_BGR2GRAY).astype(np.uint8)


def _frames(path: Path, start: float, seconds: float, gate: Gate) -> Array:
    return np.stack(
        list(
            read_frames(
                path,
                fps=_FPS,
                start=start - 0.004,
                seconds=seconds,
                box=_BOX,
                gate=gate,
            )
        )
    )


def _white(path: Path, start: float, seconds: float, gate: Gate) -> Array:
    """目盛りが白く光る割合。満タンの間は、インクの色に依らず白くなる。"""
    f = np.asarray(_frames(path, start, seconds, gate))
    return (f[:, _WHITE_RING].min(-1) > 170).mean(1)


def _full_time(path: Path, t: float, gate: Gate) -> float:
    a = np.asarray(_white(path, t - 0.6, 2.4, gate)) > 0.15
    # 白が0.4秒続いた最初。背景の白が一瞬よぎるのを除く
    on = np.flatnonzero(np.convolve(a, np.ones(24), "valid") >= 22)
    return t - 0.6 + float(on[0]) / _FPS if len(on) else t


def _use_time(path: Path, t: float, gate: Gate) -> float:
    b = np.asarray(_white(path, t - 0.8, 1.4, gate))
    off = np.flatnonzero((b[:-1] > 0.12) & (b[1:] < 0.1))
    if not len(off):
        return t - _LAG
    return t - 0.8 + (float(off[-1]) + 1) / _FPS - _LAG


def _drain(
    path: Path,
    used: float,
    gate: Gate,
) -> tuple[float, tuple[float, ...]]:
    """目盛りが空になる時刻と、そこまでの残量。"""
    f = np.asarray(_frames(path, used, _LONGEST, gate))
    px = np.ascontiguousarray(f[:, _TICKS]).astype(np.uint8)
    hsv = cv2.cvtColor(px, cv2.COLOR_BGR2HSV).astype(int)
    near = np.abs((hsv[..., 0] - _ORANGE + 90) % 180 - 90) < 16
    lit = near & (hsv[..., 1] > 120) & (hsv[..., 2] > 170)
    level = lit.mean(1)
    base = max(1e-3, float(level[:30].max()) - _BARE)
    level = np.clip(level - _BARE, 0, None)
    # 使い終わるとすぐ次がたまり始めるので、少し残っていても空とみなす
    dry = np.convolve(level < 0.1 * base, np.ones(12), "valid") >= 12
    gone = np.flatnonzero(dry)
    gone = gone[gone > 30]
    n = int(gone[0]) if len(gone) else len(level)
    left = np.clip(level[:n] / base, 0, 1)
    # 発動の直後は目盛りが白く光り、色では読めない
    left[: int(level[:30].argmax())] = 1
    left = np.minimum.accumulate(left)
    return used + n / _FPS, tuple(round(float(v), 3) for v in left)


def read_specials(
    path: Path,
    charges: Sequence[SpecialCharge],
    gate: Gate,
) -> SpecialReading | None:
    """charges の時刻を詰める。1回も満タンにならなければ None。"""
    if not charges:
        return None
    out: list[SpecialMoment] = []
    for c in charges:
        full = c.full if c.resumed else _full_time(path, c.full, gate)
        if c.how != "use":
            if full < c.end:
                out.append(SpecialMoment(full, c.end, c.how, c.resumed))
            continue
        end = _use_time(path, c.end, gate)
        if end <= full:
            continue
        empty, left = _drain(path, end, gate)
        out.append(SpecialMoment(full, end, "use", c.resumed, empty, left))
    if not out:
        return None
    frame = next(
        read_frames(
            path,
            fps=_FPS,
            start=min(out[0].full + 1.0, out[0].end - 0.05),
            count=1,
            gate=gate,
        )
    )
    return SpecialReading(tuple(out), gauge_icon(frame))
