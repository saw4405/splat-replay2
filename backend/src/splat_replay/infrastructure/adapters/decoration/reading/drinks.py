"""エナジースタンドのドリンクを、だれがいつ飲んだかを読む。

飲んだ瞬間は頭上の「黒丸に白い缶」の印で、効果中は体の周りを回る山形の印で
見分ける。山形は相手の効果中にも出るので、始まりは缶の印で決める。
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import Executor
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import MatchReading

from ..assets import DecorationAssets
from ..gate import Gate
from ..media import SCAN_FPS, read_gray
from .matching import Image

STANDARD_SECONDS = 17.0  # 効果の標準の長さ
_FPS = SCAN_FPS["squad"]  # 缶を探す毎秒のコマ数
_CAN, _SURE_CAN, _CHEVRON = 0.84, 0.90, 0.86  # 印とみなす一致度
_WORN_FPS = 8


@dataclass(frozen=True)
class DrinkEffect:
    start: float
    end: float
    how: Literal["death", "time"]


@dataclass(frozen=True)
class DrinkReading:
    mine: tuple[DrinkEffect, ...]
    mates: tuple[float, ...]  # 味方のだれかが飲んだ時刻


@dataclass(frozen=True)
class CanHit:
    t: float
    x: int
    y: int
    score: float


@dataclass(frozen=True)
class _Mark:
    """1人の頭上に、続けて出た缶の印。"""

    t: float
    seconds: float
    x: float
    y: float


def can_mark(root: Path) -> Image:
    """缶の印の見本。円の内側だけを使う。"""
    return _shrink(DecorationAssets(root).image("mark_can"), 31)[4:27, 5:26]


def find_cans(f: Image, i: int, can: Image) -> list[CanHit]:
    """録画の先頭から i コマ目の、縮めた明るさの画像から缶の印を探す。"""
    out: list[CanHit] = []
    r = cv2.matchTemplate(f, can, cv2.TM_CCOEFF_NORMED)
    for _ in range(6):
        _, v, _, (x, y) = cv2.minMaxLoc(r)
        if v < _CAN:
            break
        t = round(i / _FPS, 2)
        out.append(CanHit(t, 2 * (x + 10), 2 * (y + 11), round(v, 3)))
        r[max(0, y - 12) : y + 13, max(0, x - 12) : x + 13] = 0
    return out


def find_chevrons(
    path: Path, root: Path, start: float, gate: Gate
) -> list[float]:
    """飲んだ後24秒のうち、自キャラの周りに山形が見えた時刻。"""
    mark = DecorationAssets(root).image("mark_chevron")
    marks = [
        cv2.resize(mark, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
        for s in (0.32, 0.4, 0.48, 0.56)
    ]
    frames = read_gray(
        path,
        start=start,
        seconds=24,
        filters=f"fps={_WORN_FPS},crop=640:660:640:300,"
        "scale=320:330:flags=area",
        size=(320, 330),
        gate=gate,
    )
    return [
        i / _WORN_FPS
        for i, f in enumerate(frames)
        if any(
            cv2.matchTemplate(f, m, cv2.TM_CCOEFF_NORMED).max() >= _CHEVRON
            for m in marks
        )
    ]


def _shrink(image: Image, n: int) -> Image:
    return cv2.resize(image, (n, n), interpolation=cv2.INTER_AREA).astype(
        np.uint8
    )


def _marks(hits: Sequence[CanHit]) -> list[_Mark]:
    """同じ印を時間でつなぐ。"""
    rows: list[list[CanHit]] = []
    for h in hits:
        for row in rows:
            last = row[-1]
            near = abs(last.x - h.x) + abs(last.y - h.y) < 300
            if 0 < h.t - last.t < 0.55 and near:
                row.append(h)
                break
        else:
            rows.append([h])
    return [
        _Mark(
            row[0].t,
            row[-1].t - row[0].t,
            float(np.median([h.x for h in row])),
            float(np.median([h.y for h in row])),
        )
        for row in rows
        if len(row) >= 3 and max(h.score for h in row) >= _SURE_CAN
    ]


def read_drinks(
    path: Path,
    match: MatchReading,
    cans: Sequence[CanHit],
    root: Path,
    pool: Executor,
    gate: Gate,
) -> DrinkReading:
    marks = [m for m in _marks(cans) if match.zero <= m.t < match.play[1]]
    # 自キャラの頭上。画面の端に張り付いた印は味方
    near = [m for m in marks if 760 < m.x < 1160 and m.y < 900]
    worn = [pool.submit(find_chevrons, path, root, m.t, gate) for m in near]
    own = _own(match, list(zip(near, (w.result() for w in worn), strict=True)))
    mates: list[float] = []
    for m in marks:
        # 同じ人を2回数えることがあるので、続いたものは1回にする
        if m not in near and (not mates or m.t - mates[-1] > 2):
            mates.append(m.t)
    return DrinkReading(_effects(match, own), tuple(mates))


def _next_death(match: MatchReading, t: float) -> float:
    return next((d.t for d in match.deaths if d.t > t), 1e9)


def _own(
    match: MatchReading, near: Sequence[tuple[_Mark, list[float]]]
) -> list[tuple[_Mark, list[float]]]:
    out: list[tuple[_Mark, list[float]]] = []
    for mark, worn in near:
        # 山形が出ないなら自分ではない。すぐやられた回だけは、足りなくても認める
        lived = _next_death(match, mark.t) - mark.t >= 3
        if sum(u < 2.5 for u in worn) < 3 and lived:
            continue
        if not out or mark.t - out[-1][0].t >= 2:
            out.append((mark, worn))
            continue
        # 近くの味方と同時に飲むと2つ出る。頭上に長くいるほうが自分
        last = out[-1][0]
        if (mark.seconds, -abs(mark.x - 960)) > (
            last.seconds,
            -abs(last.x - 960),
        ):
            out[-1] = (mark, worn)
    return out


def _effects(
    match: MatchReading, own: Sequence[tuple[_Mark, list[float]]]
) -> tuple[DrinkEffect, ...]:
    out: list[DrinkEffect] = []
    for i, (mark, worn) in enumerate(own):
        last = 0.0
        for u in worn:
            if u - last > 3:
                break
            last = u
        # 効果が長いギアの回だけ、山形が消えた時刻を使う
        standard = last < STANDARD_SECONDS + 0.6
        end = mark.t + (STANDARD_SECONDS if standard else last + 0.15)
        if i + 1 < len(own):
            end = min(end, own[i + 1][0].t)
        death = _next_death(match, mark.t)
        how: Literal["death", "time"] = "death" if death <= end else "time"
        stop = round(min(end, death, match.play[1]), 2)
        out.append(DrinkEffect(mark.t, stop, how))
    return tuple(out)
