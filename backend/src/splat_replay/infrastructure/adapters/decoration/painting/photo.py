"""見せ場の写真。撮った画面が右下へ縮み、勝敗画面で1枚ずつ見せる。"""

from __future__ import annotations

from collections.abc import Callable, Sequence

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import MatchEvent, clamp

from ..photos import SCENE, Photo
from .compositing import (
    Color,
    Image,
    ease,
    filled,
    over,
    rotate,
    scale,
    sticker,
)

_FRAME = 0.16  # 白い枠だけが縮む秒数
_START, _END = 0.38, 0.19  # 写真が見え始める幅と、落ち着く幅（画面との比）
_MARGIN = 44
_PAPER: Color = (250, 250, 250)
_CARD: Color = (244, 248, 250)
_WIDE = 500  # 勝敗画面の写真の幅
SHOW, TURN = 0.24, 1.92  # 勝敗画面で最初の1枚が出るまでと、全部の持ち時間
_SPOTS = ((1010, 440, -4.0), (930, 455, 4.0), (985, 445, -2.0))
_HAND = (1500, 720)  # 写真が出てくる、ソマルの手元


class PhotoPainter:
    def __init__(
        self,
        photos: Sequence[Photo],
        finish: MatchEvent | None,
        tag: Callable[[str, int, float], Image],
    ) -> None:
        self.photos = photos
        self.finish = finish
        self._tag = tag
        self._pictures: dict[int, Image] = {}
        self._cards: dict[tuple[int, float], Image] = {}

    def paint(self, im: Image, t: float) -> None:
        if self.finish and t >= self.finish.t:
            self._reveal(im, t - self.finish.t)
            return
        for i, photo in enumerate(self.photos):
            if photo.at <= t < photo.until:
                self._snap(im, i, t - photo.at, photo.until - t)

    def _picture(self, i: int) -> Image:
        if i not in self._pictures:
            im = cv2.imread(str(self.photos[i].path), cv2.IMREAD_COLOR)
            if im is None:
                raise FileNotFoundError("見せ場の写真がありません")
            self._pictures[i] = im.astype(np.uint8)
        return self._pictures[i]

    def _snap(self, im: Image, i: int, u: float, left: float) -> None:
        """大きい間は白い枠だけにして、試合を隠さない。"""
        if u < _FRAME:
            k = 1 - (1 - _START) * ease(u / _FRAME)
        else:
            rest = (1 - clamp((u - _FRAME) / 0.42)) ** 3
            k = _END + (_START - _END) * rest
        out = ease(1 - left / 0.22)
        k *= 1 - 0.55 * out
        w, h = round(1920 * k), round(1080 * k)
        gap = _MARGIN * min(1.0, (1 - k) / (1 - _END)) - 60 * out
        x, y = round(1920 - gap - w), round(1080 - gap - h)
        if u < _FRAME:
            thick = round(26 * (1 - 0.35 * u / _FRAME))
            z, n = im.copy(), thick // 2
            cv2.rectangle(
                z, (x + n, y + n), (x + w - n, y + h - n), _PAPER, thick
            )
            cv2.addWeighted(z, 0.85, im, 0.15, 0, im)
            return
        edge = max(5, round(w * 0.03))
        small = cv2.resize(
            self._picture(i), (w, h), interpolation=cv2.INTER_AREA
        ).astype(np.float32)
        small += (255 - small) * 0.5 * max(0.0, 1 - (u - _FRAME) / 0.12)
        z = filled(h + 2 * edge, w + 2 * edge, _PAPER)
        z[..., 3] = 255
        z[edge : edge + h, edge : edge + w, :3] = small
        z = rotate(sticker(z, 0, 3, 10), -4 * ease((u - 0.2) / 0.35))
        _center(im, z, x + w / 2, y + h / 2, 1 - out)

    def _card(self, i: int, dev: float) -> Image:
        """白フチの写真。dev は現像の進み具合。"""
        key = i, round(dev, 2)
        if key not in self._cards:
            w, h = _WIDE, round(_WIDE * 0.75)
            edge, foot = round(w * 0.05), round(w * 0.2)
            z = filled(h + edge + foot, w + 2 * edge, _CARD)
            z[..., 3] = 255
            f = cv2.resize(
                self._picture(i)[SCENE], (w, h), interpolation=cv2.INTER_AREA
            ).astype(np.float32)
            dark = np.array((52, 40, 38), np.float32)
            f = dark + (f - dark) * dev + 90 * dev * (1 - dev)
            z[edge : edge + h, edge : edge + w, :3] = f.clip(0, 255)
            if dev > 0.9:
                s = self._tag(
                    self.photos[i].text, round(foot * 0.74), w * 0.96
                )
                _center(z, s, z.shape[1] / 2, h + edge + foot / 2)
            self._cards[key] = z
        return self._cards[key]

    def _reveal(self, im: Image, u: float) -> None:
        """勝敗画面を隠しすぎないよう、1枚ずつ大きくなって消える。"""
        count = len(self.photos)
        for i, start in enumerate(turns(count)):
            life = TURN / count + (0.06 if count > 1 else -0.1)
            v = u - start
            if not 0 <= v < life:
                continue
            go = 1 - (1 - min(1.0, v / 0.26)) ** 3
            end = ease((v - life + 0.15) / 0.15)
            x, y, tilt = _SPOTS[i % len(_SPOTS)]
            k = 0.16 + 0.74 * go + 0.16 * v / life + 0.22 * end
            z = scale(self._card(i, clamp((v - 0.08) / 0.2)), k)
            z = rotate(sticker(z, 0, 4, 12), tilt + 22 * (1 - go))
            _center(
                im,
                z,
                _HAND[0] + (x - _HAND[0]) * go,
                _HAND[1] + (y - _HAND[1]) * go,
                1 - end,
            )


def turns(count: int) -> tuple[float, ...]:
    """勝敗画面で、それぞれの写真が出る秒。"""
    return tuple(SHOW + TURN / count * i for i in range(count))


def _center(
    im: Image, s: Image, x: float, y: float, opacity: float = 1.0
) -> None:
    over(im, s, x - s.shape[1] / 2, y - s.shape[0] / 2, opacity)
