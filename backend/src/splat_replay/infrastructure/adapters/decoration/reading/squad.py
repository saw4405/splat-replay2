"""上部の編成アイコンから、両チームの生存とスペシャル満タンを読む。

倒れた選手は黒地に灰色の×、満タンの選手はチーム色が抜けて白っぽく光る。
アイコンの間隔は形勢で伸び縮みするので、時計側の端を固定して毎コマ合わせる。
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import SquadState

from ..media import SCAN_FPS, SQUAD_BAND
from .matching import Array, Image, brightest, darkest

RATE = SCAN_FPS["squad"]
BAND = SQUAD_BAND
BAND_LEFT = BAND[0]
_INNER = (833, 1087)  # 時計にいちばん近いアイコンの中心
_CY, _N = 69, 48
_STEPS = [int(s) for s in np.arange(71, 103, 2)]
_y, _x = np.mgrid[0:_N, 0:_N] / _N - 0.5 + 0.5 / _N
# 裾の左半分（右下にはブキのバッジが掛かる）と、頭の先
_BODY = ((_x > -0.27) & (_x < 0.0) & (_y > 0.28) & (_y < 0.39)) | (
    (np.abs(_x) < 0.07) & (_y > -0.38) & (_y < -0.27)
)
_WHOLE = (_x**2 + _y**2 < 0.33**2) | _BODY
_USED = np.flatnonzero(_WHOLE)
_IN_BODY = np.flatnonzero(_BODY.ravel()[_USED])


@dataclass(frozen=True)
class Lamps:
    """1コマの編成アイコンの読み。"""

    spacing: tuple[int, int]  # 側ごとのアイコンの間隔
    # 側 × 時計に近い順の4人 × (チーム色・×・白光り)の割合
    shares: Array


def lamp_center(side: int, index: int, spacing: float) -> float:
    """アイコンの中心の、画面での横位置。"""
    return _INNER[side] + (2 * side - 1) * spacing * index


def _patches(f: Image, s: float) -> Array:
    """(8, 画素, 3) 時計に近い順に両チーム4人ずつ。判定に使う画素だけを返す。"""
    k = _N / s
    out = np.empty((8, len(_USED), 3), np.uint8)
    for n in range(8):
        x = lamp_center(n // 4, n % 4, s) - BAND_LEFT
        m = np.array(
            [[k, 0, _N / 2 - x * k], [0, k, _N / 2 - _CY * k]], np.float32
        )
        patch = cv2.warpAffine(f, m, (_N, _N), flags=cv2.INTER_AREA)
        out[n] = patch.reshape(-1, 3).take(_USED, 0)
    return out


def _shares(p: Array, ink: Array) -> Array:
    """チーム色・×の黒と灰・白光り の割合。"""
    q = np.asarray(p, np.uint8)
    lo8, hi8 = darkest(q), brightest(q)
    c, lo, hi = q[:, _IN_BODY], lo8[:, _IN_BODY], hi8[:, _IN_BODY]
    color = np.repeat(np.asarray(ink, np.float32), 4, 0)[:, None]
    away = np.abs(c.astype(np.float32) - color) < 75
    team = away[..., 0] & away[..., 1] & away[..., 2]
    floor = color.min(-1) + 60
    glow = (hi > 170) & (lo > floor) & ~team
    gray = (hi8 - lo8 < 32) & (hi8 < 175)
    # 灰色の壁と区別する。×の後ろの体は黒い
    dead = gray.mean(-1) * ((hi < 70).mean(-1) > 0.35)
    out = np.stack([team.mean(-1), dead, glow.mean(-1)], -1)
    return out.reshape(2, 4, 3)


def _shows_clock(f: Image) -> bool:
    """黒地の時計が出ているか。数字は白、残り1分からは黄色。"""
    c = f[45:105, 408:528]
    return bool(
        (darkest(c) < 50).mean() > 0.45
        and (c[..., 1:].min(2) > 180).mean() > 0.05
    )


def read_lamps(
    f: Image, ink: Array, *, needs_clock: bool = True
) -> Lamps | None:
    """BAND の範囲の画像から読む。時計が出ていなければ None。"""
    if needs_clock and not _shows_clock(f):
        return None
    # 粗く当ててから、よい所の両隣だけ見る
    got = {s: np.asarray(_shares(_patches(f, s), ink)) for s in _STEPS[::2]}

    def best(side: int) -> int:
        return max(got, key=lambda s: got[s][side].max(-1).sum())

    for s in {b + e for b in (best(0), best(1)) for e in (-2, 2)}:
        got[s] = np.asarray(_shares(_patches(f, s), ink))
    us, them = best(0), best(1)
    return Lamps((us, them), np.stack([got[us][0], got[them][1]]))


def _states(got: list[Lamps | None]) -> list[tuple[str | None, str | None]]:
    """1秒弱の多数決で、×が出る瞬間の白い光や点滅をならす。"""
    n = len(got)
    raw = np.full((n, 2, 4), -1)
    for i, g in enumerate(got):
        if g is not None and (g.shares.max(-1) >= 0.35).all():
            raw[i] = g.shares.argmax(-1)
    out: list[tuple[str | None, str | None]] = []
    for i in range(n):
        w = raw[max(0, i - 2) : i + 3]
        w = w[w[:, 0, 0] >= 0]
        if raw[i, 0, 0] < 0 or len(w) < 3:
            out.append((None, None))
            continue
        us, them = (
            "".join(
                "1xS"[np.bincount(w[:, j, k], minlength=3).argmax()]
                for k in range(4)
            )
            for j in range(2)
        )
        out.append((us[::-1], them))
    return out


def squad_changes(got: list[Lamps | None]) -> list[SquadState]:
    """変わり目ごとの8人の状態。"""
    out: list[SquadState] = []
    for i, (us, them) in enumerate(_states(got)):
        if not out or (out[-1].us, out[-1].them) != (us, them):
            out.append(SquadState(round(i / RATE, 2), us, them))
    return out
