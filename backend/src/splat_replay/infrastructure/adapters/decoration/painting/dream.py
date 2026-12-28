"""倒れたソマルの夢。雲の中で、やられる直前の映像が流れる。"""

from __future__ import annotations

from collections.abc import Generator, Sequence
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from splat_replay.domain.services.match_dream import Dream

from ..media import Box, read_frames
from .compositing import (
    Color,
    Image,
    back,
    blur,
    ease,
    ellipse,
    filled,
    over,
    sticker,
    triple,
)

_CENTER, _SIZE = (450, 712), (580, 326)  # 雲の中身の中心と大きさ
_FILM = (640, 386)  # 雲のふちまで届くよう、中身より広く取る
_BOX: Box = (362, 200, 1556, 920)  # 録画から見せる範囲
_FPS = 30
_BURST, _GONE = 0.13, 0.45  # 白くなって割れるまでと、かけらが消えるまで
_CLOUD: Color = (255, 250, 246)
_DOTS = ((338, 452, 9), (350, 484, 13), (366, 522, 18))  # 頭から雲までの丸


@lru_cache(16)
def _cloud(n: int) -> tuple[Image, Image]:
    """ふくらんだり縮んだりする16通りの (雲, 中身の形)。2倍で描いて縮める。"""
    (w, h), pad, q = _SIZE, 70, 2
    wide, high = w + 2 * pad, h + 2 * pad
    m = np.zeros((high * q, wide * q), np.uint8)
    cv2.ellipse(
        m, (wide, high), (w * q // 2, h * q // 2), 0, 0, 360, (255,), -1
    )
    rng = np.random.default_rng(4)
    for i in range(15):
        a = i / 15 * 2 * np.pi
        c, s = float(np.cos(a)), float(np.sin(a))
        x = wide / 2 + np.sign(c) * abs(c) ** 0.62 * w * 0.43
        y = high / 2 + np.sign(s) * abs(s) ** 0.62 * h * 0.43
        r = h * 0.175 + 9 * rng.random()
        r += 4 * np.sin(n / 16 * 2 * np.pi + i * 1.9)
        cv2.circle(m, (int(x * q), int(y * q)), int(r * q), (255,), -1)
    cloud = cv2.resize(m, (wide, high), interpolation=cv2.INTER_AREA)
    inner = blur(cv2.erode(cloud, ellipse(27)), 4)
    return cloud.astype(np.uint8), inner.astype(np.uint8)


def _puff(im: Image, x: float, y: float, r: float) -> None:
    if r < 3:
        return
    n = int(r * 2 + 8)
    z = filled(n, n, _CLOUD)
    cv2.circle(z, (n // 2, n // 2), int(r), (*_CLOUD, 255), -1, cv2.LINE_AA)
    z = sticker(z, 0, 5, 6)
    over(im, z, x - z.shape[1] / 2, y - z.shape[0] / 2)


class DreamPainter:
    def __init__(self, source: Path, dreams: Sequence[Dream]) -> None:
        self.source = source
        self.dreams = dreams
        self._film: Generator[Image] | None = None
        self._playing: Dream | None = None
        self._number = -1  # 今読んでいる、夢の映像のコマ
        self._frame: Image | None = None

    def close(self) -> None:
        if self._film is not None:
            self._film.close()
        self._film = self._frame = self._playing = None
        self._number = -1

    def _read(self, dream: Dream, u: float) -> Image | None:
        """夢の長さに合わせた速さで、順に読む。"""
        count = max(1, round((dream.film_end - dream.film) * _FPS))
        number = min(count - 1, int(u / dream.span * count + 1e-6))
        if self._playing is not dream or number < self._number:
            self.close()
            self._film = read_frames(
                self.source,
                fps=_FPS,
                start=dream.film + number / _FPS,
                count=count - number,
                box=_BOX,
                threads=1,
            )
            self._playing, self._number = dream, number - 1
        while self._film is not None and self._number < number:
            f = next(self._film, None)
            if f is not None:
                self._frame = cv2.resize(
                    f, _FILM, interpolation=cv2.INTER_AREA
                ).astype(np.uint8)
            self._number += 1
        return self._frame

    def paint(self, im: Image, t: float) -> None:
        dream = next(
            (d for d in self.dreams if d.start <= t < d.pop + _GONE), None
        )
        if dream is None:
            self.close()
            return
        u, end = t - dream.start, t - dream.pop
        for i, (x, y, r) in enumerate(_DOTS):
            shown = back((u + 0.24 - 0.08 * i) / 0.2) * (1 - ease(end / 0.15))
            _puff(im, x, y + 4 * np.sin(t * 3 + i), r * shown)
        if end > _BURST:
            self._burst(im, (end - _BURST) / (_GONE - _BURST))
            return
        film = self._read(dream, min(u, dream.span))
        if film is None:
            return
        k = back(u / 0.3) * (1 + 0.1 * ease(end / _BURST))
        z = self._bubble(film, int(t * 9) % 16, end)
        if abs(k - 1) > 0.004:
            k = max(0.04, k)
            z = cv2.resize(
                z, None, fx=k, fy=k, interpolation=cv2.INTER_LINEAR
            ).astype(np.uint8)
        z = sticker(z, 0, 6, 10)
        over(im, z, _CENTER[0] - z.shape[1] / 2, _CENTER[1] - z.shape[0] / 2)

    @staticmethod
    def _bubble(film: Image, n: int, end: float) -> Image:
        cloud, inner = _cloud(n)
        f = film.astype(np.float32)
        gray = triple(f.mean(2))
        f = (gray + (f - gray) * 0.82) * 0.9 + 26  # 少し色のあせた夢の色
        if end > 0:  # やられた瞬間の白さ
            f += (255 - f) * 0.75 * (1 - end / _BURST)
        y, x = (cloud.shape[0] - _FILM[1]) // 2, (cloud.shape[1] - 640) // 2
        area = np.s_[y : y + _FILM[1], x : x + _FILM[0]]
        out = filled(cloud.shape[0], cloud.shape[1], _CLOUD)
        a = triple(inner[area].astype(np.float32) / 255)
        mixed = np.array(_CLOUD, np.float32) * (1 - a) + f * a
        out[area][..., :3] = mixed.clip(0, 255).astype(np.uint8)
        out[..., 3] = cloud
        return out

    @staticmethod
    def _burst(im: Image, v: float) -> None:
        """パチンと割れて、雲のかけらが飛ぶ。"""
        (x, y), (w, h) = _CENTER, _SIZE
        far = 0.42 + 0.35 * ease(v)
        for i in range(12):
            a = i / 12 * 2 * np.pi
            _puff(
                im,
                x + float(np.cos(a)) * w * far,
                y + float(np.sin(a)) * h * far,
                20 * (1 - v),
            )
