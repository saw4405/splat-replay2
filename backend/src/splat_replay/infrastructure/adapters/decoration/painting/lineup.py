"""射出まで、同じ動画の全試合を並べる。この試合が前へ出て、GO! で全画面になる。"""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image as PILImage
from PIL import ImageDraw

from ..assets import DecorationAssets
from ..media import HEIGHT, WIDTH, read_frames
from .compositing import Color, Image, clamp, ease, over

SHEET_FPS = 30
GO_AFTER = 9.65  # ルール画面の白が明けてから、GO! が出るまで。全試合で同じ
OPEN = 0.4  # GO! から全画面になるまで
_GROW = 0.55  # 並びから前へ出るまで
_LEAST_SPLIT = 5  # 前へ出た画面を、縦横とも画面の8割より小さくしない
_BACK: Color = (20, 14, 16)
_GOLD: Color = (70, 235, 255)
_BLUE: Color = (250, 190, 120)
_WHITE: Color = (255, 255, 255)
_EDGE: Color = (12, 10, 16)

Rect = tuple[float, float, float, float]  # 左, 上, 幅, 高さ


@dataclass(frozen=True)
class LineupPlan:
    """描画と音に渡す、並びの計画。白＝ルール画面の白が明ける時刻。"""

    sheet: Path  # 全試合を1枚に並べた映像
    sheet_white: float
    white: float  # この試合の白
    index: int
    won: tuple[bool | None, ...]
    others: tuple[tuple[Path, float], ...]  # ほかの試合の録画と白
    zoom: float  # 前へ出始める時刻

    @property
    def go(self) -> float:
        return self.white + GO_AFTER

    @property
    def end(self) -> float:
        return self.go + OPEN


def columns(count: int) -> int:
    """並びの列数。勝敗の数を書く枠を1つ足して、正方に近く並べる。"""
    return next(c for c in range(2, 99) if c * c > count)


def cell(count: int) -> tuple[int, int]:
    """並びの1枠の大きさ。映像に使えるよう偶数にする。"""
    c = columns(count)
    return WIDTH // c // 2 * 2, HEIGHT // c // 2 * 2


@lru_cache(4)
def layout(count: int) -> tuple[tuple[Rect, ...], tuple[Rect, ...], Rect]:
    """(最初の並び, 左端と下端に寄せた並び, 前へ出た試合)。

    並びの最後の枠は、ここまでの勝敗。
    """
    c, (w, h) = columns(count), cell(count)
    top = (HEIGHT - h * -(-(count + 1) // c)) // 2
    first: list[Rect] = [
        (i % c * w, top + i // c * h, w, h) for i in range(count)
    ]
    x = count % c * w
    first.append((x, top + count // c * h, WIDTH - x, h))

    k = max(_LEAST_SPLIT, -(-(count + 2) // 2))
    a, b = WIDTH / k, HEIGHT / k
    side: list[Rect] = [(0, i * b, a, b) for i in range(k)]
    side += [(i * a, HEIGHT - b, a, b) for i in range(1, k)]
    last = side[max(count, k - 1)]  # 縦に余る少ない試合数では、下の段全部
    return (
        tuple(first),
        (*side[:count], (last[0], last[1], WIDTH - last[0], b)),
        (a, 0, WIDTH - a, HEIGHT - b),
    )


def _between(a: Rect, b: Rect, u: float) -> Rect:
    return (
        a[0] + (b[0] - a[0]) * u,
        a[1] + (b[1] - a[1]) * u,
        a[2] + (b[2] - a[2]) * u,
        a[3] + (b[3] - a[3]) * u,
    )


def _progress(plan: LineupPlan, t: float) -> tuple[float, float]:
    """(前へ出た度合い, 全画面になった度合い)。"""
    return ease((t - plan.zoom) / _GROW), ease((t - plan.go) / OPEN)


def shares(plan: LineupPlan, t: float) -> tuple[float, float]:
    """見えている広さの割合。(この試合, ほかの1試合あたり)。"""
    count = len(plan.won)
    first, side, front = layout(count)
    near, full = _progress(plan, t)
    _, _, w, h = _between(first[0], front, near)
    own, whole = w * h, WIDTH * HEIGHT
    _, _, w, h = _between(first[0], side[0], near)
    rest = w * h * (count - 1) * (1 - full)  # 全画面になるほど隠れる
    own += (whole - own) * full
    return own / (own + rest), rest / (own + rest) / (count - 1)


def tally(won: tuple[bool | None, ...], index: int) -> str:
    """ここまでの勝敗。分からない試合があれば、数を作らない。"""
    past = won[:index]
    if not past or None in past:
        return f"全{len(won)}試合"
    return f"{past.count(True)}勝{past.count(False)}敗"


class LineupPainter:
    def __init__(self, plan: LineupPlan, assets: DecorationAssets) -> None:
        self.plan = plan
        self.assets = assets
        self._sheet: Generator[Image] | None = None
        self._number = -1  # 今読んでいる並びのコマ
        self._tiles: Image | None = None
        self._texts: dict[tuple[str, int, Color], Image] = {}

    def close(self) -> None:
        if self._sheet is not None:
            self._sheet.close()
        self._sheet = self._tiles = None
        self._number = -1

    def _read(self, t: float) -> Image | None:
        """白が同じ時刻に明けるように合わせた、並びのコマ。"""
        at = max(0.0, t + self.plan.sheet_white - self.plan.white)
        number = int(at * SHEET_FPS + 0.01)
        if self._sheet is None or number < self._number:
            self.close()
            self._sheet = read_frames(
                self.plan.sheet,
                fps=SHEET_FPS,
                start=number / SHEET_FPS - 0.004,
                threads=1,
            )
            self._number = number - 1
        while self._number < number:  # 末尾より後は、最後のコマのまま
            self._tiles = next(self._sheet, self._tiles)
            self._number += 1
        return self._tiles

    def paint(self, im: Image, t: float) -> None:
        plan = self.plan
        if t >= plan.end:
            self.close()
            return
        tiles, own = self._read(t), im.copy()
        near, full = _progress(plan, t)
        first, side, front = layout(len(plan.won))
        im[:] = _BACK
        for i, (a, b) in enumerate(zip(first, side, strict=True)):
            r = _between(a, b, near)
            if i == len(plan.won):
                text = tally(plan.won, plan.index)
                self._text(im, text, r, min(r[3] * 0.37, r[2] / 5.2))
            elif i == plan.index:
                x0, y0, x1, y1 = _inner(r, 3)
                im[y0:y1, x0:x1] = _GOLD
                self._text(im, f"{i + 1}戦目", r, r[3] * 0.28)
            else:
                self._tile(im, tiles, i, r, near)
        frame = round(6 * (1 - full))
        around = _between(
            _between(first[plan.index], front, near),
            (0, 0, WIDTH, HEIGHT),
            full,
        )
        x0, y0, x1, y1 = _inner(around, 0)
        im[y0:y1, x0:x1] = _GOLD
        _place(im, own, _inner(around, frame))

    def _tile(
        self, im: Image, tiles: Image | None, i: int, r: Rect, near: float
    ) -> None:
        past, count = i < self.plan.index, len(self.plan.won)
        if tiles is not None:
            w, h = cell(count)
            x, y = i % columns(count) * w, i // columns(count) * h
            q = tiles[y : y + h, x : x + w]
            # これからの試合は、この試合が前へ出たら暗くする
            _place(im, q, _inner(r, 3), 1 if past else 1 - 0.45 * near)
        won = self.plan.won[i] if past else None
        if won is None:
            self._text(im, f"{i + 1}戦目", r, r[3] * 0.22)
            return
        word, color = ("WIN", _GOLD) if won else ("LOSE", _BLUE)
        self._text(im, word, r, r[3] * 0.355, color)
        s = self._letters(str(i + 1), r[3] * 0.15, _WHITE)
        over(im, s, r[0] + r[3] * 0.06, r[1] + r[3] * 0.05)

    def _text(
        self,
        im: Image,
        text: str,
        r: Rect,
        size: float,
        color: Color = _WHITE,
    ) -> None:
        s = self._letters(text, size, color)
        x, y = r[0] + r[2] / 2, r[1] + r[3] / 2
        over(im, s, x - s.shape[1] / 2, y - s.shape[0] / 2)

    def _letters(self, text: str, size: float, color: Color) -> Image:
        key = text, round(size), color
        if key not in self._texts:
            font, edge = self.assets.font(key[1]), round(size * 0.11)
            box = font.getbbox(text, stroke_width=edge)
            left, top = int(box[0]), int(box[1])
            shape = int(box[2]) - left + 2, int(box[3]) - top + 2
            q = PILImage.new("RGBA", shape)
            ImageDraw.Draw(q).text(
                (1 - left, 1 - top),
                text,
                font=font,
                fill=(*color[::-1], 255),
                stroke_width=edge,
                stroke_fill=(*_EDGE[::-1], 255),
            )
            self._texts[key] = cv2.cvtColor(
                np.asarray(q), cv2.COLOR_RGBA2BGRA
            ).astype(np.uint8)
        return self._texts[key]


def _inner(r: Rect, gap: int) -> tuple[int, int, int, int]:
    """内側に gap だけ狭めた (左, 上, 右, 下)。"""
    return (
        round(r[0]) + gap,
        round(r[1]) + gap,
        round(r[0] + r[2]) - gap,
        round(r[1] + r[3]) - gap,
    )


def _place(
    im: Image, s: Image, box: tuple[int, int, int, int], light: float = 1
) -> None:
    x0, y0, x1, y1 = box
    way = cv2.INTER_AREA if x1 - x0 < s.shape[1] else cv2.INTER_LINEAR
    z = cv2.resize(s, (x1 - x0, y1 - y0), interpolation=way)
    if light < 1:
        z = cv2.convertScaleAbs(z, alpha=clamp(light))
    im[y0:y1, x0:x1] = z
