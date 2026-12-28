"""冒頭の予告。ルール画面の上に、このあと起きる場面を先に見せる。

最後はソマルが、玉に縮んだ映像を舌で食べて隠す。録画の長さは変えない。
"""

from __future__ import annotations

from collections.abc import Callable, Generator
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import clamp
from splat_replay.domain.services.match_opening import (
    EAT,
    OpeningScene,
    SceneKind,
    title_rows,
)

from ..media import HEIGHT, WIDTH, read_frames
from .character import (
    AIM,
    SIZE,
    SPRITE,
    TONGUE_OUT,
    Character,
    Mouth,
    blend_cels,
    bulge,
    lick,
    ping,
)
from .compositing import Color, Floats, Image, ease, over, sticker
from .headline import INK as DARK
from .headline import SHAPES, Row, headline
from .ink import InkArt

_FPS = 60
_SCALE = 1.32  # ソマルの大きさ
_PALE: Color = (238, 236, 232)  # どちらの色にも染まっていない姿
_TIP = (840, 330)  # 映像が縮んで玉になる所。ソマルの描画枠の中
_SWALLOW = 0.36  # 舌が玉に届いてから、食べ終わるまで
_LEAVE = 0.8  # 食べ終わってから、引っこみきるまで
# ソマルが左に立つ場面。ほかは右
_LEFT: tuple[SceneKind, ...] = ("wipe", "last", "hold", "ahead", "even")
# 場面ごとの表情: 原画のコマの範囲と、進む速さ
_MOOD: dict[SceneKind, tuple[int, int, int]] = {
    "wipe": (57, 69, 9),
    "wiped": (57, 66, 5),
    "last": (321, 331, 9),
    "hold": (321, 331, 9),
    "ko": (57, 69, 9),
    "behind": (57, 66, 5),
    "ahead": (57, 69, 6),
    "even": (57, 69, 5),
    "nuri": (57, 69, 7),
}


@dataclass(frozen=True)
class OpeningPlan:
    """描画と音に渡す、予告の計画。"""

    scene: OpeningScene
    line: str  # 句の名前
    mouth: Mouth

    @property
    def bite(self) -> float:
        """舌が玉に届く時刻。先の場面の映像は、ここまで。"""
        return self.scene.seconds + EAT - _SWALLOW

    @property
    def end(self) -> float:
        return self.scene.seconds + EAT + _LEAVE


class OpeningPainter:
    def __init__(
        self,
        path: Path,
        plan: OpeningPlan,
        character: Character,
        ink: InkArt,
        shape: int,
    ) -> None:
        self.path = path
        self.plan = plan
        self.scene = plan.scene
        self.character = character
        self.ink = ink
        self.shape = shape
        self.left = plan.scene.kind in _LEFT
        self._ahead: Generator[Image] | None = None
        self._titles: dict[tuple[Row, ...], Image] = {}

    def paint(self, im: Image, t: float) -> None:
        if t >= self.plan.end:
            return
        if t < self.plan.bite:
            ahead = self._next(t)
            if ahead is not None:
                self._preview(im, ahead, t)
        self._somaru(im, t)

    def close(self) -> None:
        if self._ahead is not None:
            self._ahead.close()
            self._ahead = None

    def _next(self, t: float) -> Image | None:
        """先の場面のコマ。続けて呼ぶと、1コマずつ進む。"""
        if self._ahead is None:
            self._ahead = read_frames(
                self.path,
                fps=_FPS,
                start=self.scene.t + t - 0.004,
                count=round((self.plan.bite - t) * _FPS) + 2,
            )
        return next(self._ahead, None)

    def _spot(self) -> tuple[float, float]:
        """玉の画面上の位置。"""
        tall = self.character.assets.character.shape[1]
        y = HEIGHT - round(tall * SIZE / SPRITE * _SCALE) - 26 + _TIP[1]
        return (_TIP[0] - 60 if self.left else WIDTH + 60 - _TIP[0]), y

    def _preview(self, im: Image, ahead: Image, t: float) -> None:
        # 読み終わったころに明るくして、場面を見せる
        calm = ease((t - 1.7) / 0.35)
        u = clamp((t - self.scene.seconds) / (EAT - _SWALLOW))
        # 上のカウントと時計は暗くせず、見出しの所だけ落とす
        y = np.arange(HEIGHT, dtype=np.float32)[:, None, None]
        d = np.clip((y - 250) / 130, 0, 1) * (0.62 - 0.42 * calm)
        gray = cv2.cvtColor(
            cv2.cvtColor(ahead, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR
        )
        z = ahead * (1 - d) + gray * d * 0.35
        if u > 0:  # 縮むあいだに、玉の色へ変わる
            a = self._hole(u)
            w = ease((u - 0.45) / 0.5)
            grown = cv2.dilate(a[..., 0], np.ones((15, 15)))[..., None]
            rim = np.clip(grown - a, 0, 1) * (1 - w)
            z = z * (1 - w) + np.array(_PALE, np.float32) * w
            z = (
                im * (1 - a) * (1 - rim)
                + np.array(DARK, np.float32) * rim * (1 - a)
                + z * a
            )
        im[:] = z.clip(0, 255).astype(np.uint8)
        if u < 0.5:
            self._title(im, t, calm, u)

    def _title(self, im: Image, t: float, calm: float, u: float) -> None:
        match = self.character.match
        s = self._lettering(title_rows(match, self.scene, self.scene.t + t))
        k = min(1.0, 1240 / s.shape[1], 690 / s.shape[0])
        k *= (1 - 0.24 * calm) * (1 + 0.05 * np.exp(-t * 9))
        k *= 1 - u * 1.4
        s = cv2.resize(
            s, None, fx=k, fy=k, interpolation=cv2.INTER_AREA
        ).astype(np.uint8)
        x = 1890 - s.shape[1] if self.left else 30
        y = 1035 - s.shape[0] if u == 0 else self._spot()[1] - s.shape[0] / 2
        over(im, s, x, y, 1 - u)

    def _lettering(self, rows: tuple[Row, ...]) -> Image:
        if rows not in self._titles:
            m = self.character.match
            s = headline(
                rows,
                m.us,
                m.them,
                self.shape % len(SHAPES),
                self.character.assets.font,
                right=not self.left,
            )
            ys, xs = np.where(s[..., 3] > 8)
            self._titles[rows] = s[
                ys.min() : ys.max() + 1, xs.min() : xs.max() + 1
            ]
        return self._titles[rows]

    def _hole(self, u: float) -> Floats:
        """映像が見える形。u=0 で全面、1 で玉。縁は飛沫の形のまま縮む。"""
        cx, cy = self._spot()
        r = 1500 * (1 - ease(u)) ** 1.6 + 26
        s = self.ink.splat(48, (255, 255, 255))[..., 3]
        ys, xs = np.where(s > 128)
        k = r / np.sqrt((s > 128).sum() / np.pi)
        m = np.array(
            [[k, 0, cx - xs.mean() * k], [0, k, cy - ys.mean() * k]],
            np.float32,
        )
        a = cv2.warpAffine(s, m, (WIDTH, HEIGHT), flags=cv2.INTER_LINEAR)
        y, x = np.ogrid[:HEIGHT, :WIDTH]
        core = np.clip(r * 0.9 - np.hypot(x - cx, y - cy) + 0.5, 0, 1)
        return np.maximum(a.astype(np.float32) / 255, core.astype(np.float32))[
            ..., None
        ]

    def _cel(self, t: float, u: float) -> float:
        a, b, speed = _MOOD[self.scene.kind]
        n = ping(a, b, t * speed)
        start, shapes = self.plan.mouth
        i = int((t - start) * 15)
        if t >= start and i < len(shapes):  # 声に合わせた口
            n = ((331, 326, 148) if a > 300 else (66, 69, 148))[shapes[i]]
        pick: tuple[tuple[float, Callable[[], float]], ...] = (
            (-0.12, lambda: 60 + 9 * ease((u + 0.3) / 0.2)),
            (-0.08, lambda: 70),
            (0.29, lambda: TONGUE_OUT),
            (0.4, lambda: 148),
        )
        if u <= -0.30:
            return n
        return next((cel() for until, cel in pick if u < until), 69)

    def _somaru(self, im: Image, t: float) -> None:
        """白い姿で問い、最後に玉を食べる。"""
        u = t - self.plan.bite  # 0 で舌が玉に届く
        out = ease((t - self.scene.seconds - EAT - 0.55) / 0.22)
        if out >= 1:
            return
        body = self.character.body(
            blend_cels(self._cel(t, u)), -0.2, t, them=_PALE
        )
        s = bulge(body, u)
        f = SIZE / SPRITE * _SCALE
        tall = round(s.shape[0] * f)
        s = cv2.resize(
            s, (round(s.shape[1] * f), tall), interpolation=cv2.INTER_AREA
        ).astype(np.uint8)
        unit = np.zeros((tall + 40, 1150, 4), np.uint8)
        unit[20 : 20 + tall, 40 : 40 + s.shape[1]] = s
        if -0.08 <= u < _SWALLOW and u > -AIM:
            at = (40, 20 + 70 * SIZE * _SCALE)
            lick(unit, u, at, np.array(_TIP, float), _PALE, _SCALE)
        if not self.left:
            unit = unit[:, ::-1]
        x = -95 - 620 * out if self.left else WIDTH - 1125 + 620 * out
        over(im, sticker(unit, 0, 7, 14), x, HEIGHT - tall - 61)
