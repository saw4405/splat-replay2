"""見本との照合と、読んだ値の列を整える共通処理。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence

import cv2
import numpy as np
from numpy.typing import NDArray

Image = NDArray[np.uint8]
Array = NDArray[np.generic]
Box = Sequence[int]
Span = tuple[float, float]


def crop(f: Image, box: Box | Array) -> Image:
    x0, y0, x1, y1 = (int(v) for v in box)
    return f[y0:y1, x0:x1]


def darkest(im: Image) -> Image:
    """画素ごとの、3色のうちいちばん暗い値。im.min(2) と同じで、ずっと速い。"""
    b, g, r = cv2.split(im)
    return cv2.min(cv2.min(b, g), r).astype(np.uint8, copy=False)


def brightest(im: Image) -> Image:
    """画素ごとの、3色のうちいちばん明るい値。im.max(2) と同じ。"""
    b, g, r = cv2.split(im)
    return cv2.max(cv2.max(b, g), r).astype(np.uint8, copy=False)


def similarity(image: Array, template: Array) -> float:
    """見本に最も近い場所の一致度。"""
    return float(
        cv2.matchTemplate(
            np.asarray(image), np.asarray(template), cv2.TM_CCOEFF_NORMED
        ).max()
    )


def corr(a: Array, b: Array) -> float:
    x = np.asarray(a, np.float32)
    y = np.asarray(b, np.float32)
    x, y = x - x.mean(), y - y.mean()
    norm = np.sqrt((x * x).sum() * (y * y).sum()) + 1e-6
    return float((x * y).sum() / norm)


def spans(times: Iterable[float], join: float, least: float) -> list[Span]:
    """近い時刻をつないで区間にする。短い区間は捨てる。"""
    out: list[list[float]] = []
    for t in times:
        if out and t - out[-1][1] <= join:
            out[-1][1] = t
        else:
            out.append([t, t])
    return [(round(a, 2), round(b, 2)) for a, b in out if b - a >= least]


def falling_steps(
    seq: Sequence[tuple[float, int]], fast: bool
) -> list[tuple[float, int]]:
    """減る向きの変化だけを採る。直後の読みと一致しない値は読み違いとみなす。

    fast は、値が次々と変わるホコ・エリア・アサリ用。
    """
    out: list[tuple[float, int]] = [(0.0, 100)]
    for i, (t, v) in enumerate(seq):
        run = [w for a, w in seq[i : i + 6] if a - t < 1.2]
        near = Counter(run)
        # 途切れず減り続けていれば、同じ値が並ばなくても本物
        falling = (
            fast
            and len(run) == 6
            and all(0 <= a - b <= 8 for a, b in zip(run, run[1:]))
        )
        before, last = out[-1]
        steady = near[v] >= 2 and (last - v <= 6 or near[v] >= 5)
        if v >= last or not (falling or steady):
            continue
        gap = last - v
        if 1 < gap <= 4 and t - before < 2.5:  # 読み飛ばした値を補う
            out += [
                (round(before + (t - before) * j / gap, 3), last - j)
                for j in range(1, gap)
            ]
        out.append((t, v))
    return out
