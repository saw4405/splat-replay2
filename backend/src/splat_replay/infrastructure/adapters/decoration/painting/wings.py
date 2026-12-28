"""ソマルの翼。効果中にたおすたびに進化し、段階ごとに違う消え方をする。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

import cv2
import numpy as np

from ..assets import DecorationAssets
from ..reading.drinks import DrinkEffect
from .compositing import (
    Color,
    Floats,
    Image,
    blur,
    ease,
    filled,
    over,
    rotate,
    sticker,
    tint,
)
from .sprite_key import cut_out

POP = 0.42  # 変身する時刻（飲んでからの秒）
FALL = 1.1  # 切れてから、翼が消え終わるまで
MORPH = 0.34  # 白い影が、前の形と次の形を行き来する秒数
_LAG = 0.45  # たおしてから、舌で食べ終わって進化するまで
_LAST = 3  # いちばん上の段階
_SPLASH = 0.45

# 段階ごとの絵。白い翼 → 羽先がチーム色 → 4枚 → 銀の鎧
_NAMES = ("wing", "wing_ink", "wing_four", "wing_armor")
# 段階ごとの、羽ばたきの絵の中の付け根
_ROOTS = {
    "up": ((768, 640), (768, 640), (768, 610), (768, 610)),
    "down": ((768, 560), (768, 400), (768, 460), (768, 450)),
}
# チーム色が始まる所と、染まり切る所。付け根からの遠さ
_INK = {1: (0.55, 0.85), 2: (0.22, 0.55)}
# 鎧の輪郭。絵の幅を800としたときの左半分で、右半分は鏡写し
# fmt: off
_ARMOR = {
    "up": (
        (188, 85), (200, 150), (238, 190), (290, 250), (330, 288),
        (372, 306), (396, 335), (399, 295), (384, 262), (369, 246),
        (371, 280), (335, 262), (296, 205), (262, 158), (215, 128),
    ),
    "down": (
        (236, 126), (262, 128), (290, 138), (318, 172), (352, 200),
        (370, 214), (367, 180), (388, 205), (399, 235), (396, 268),
        (372, 262), (330, 226), (296, 200), (268, 172), (255, 196),
        (145, 194), (208, 158), (268, 160),
    ),
}
# fmt: on
_Way = Literal["up", "down"]
_Flap = tuple[Image, float, float]  # 絵と、その中の付け根


def evolutions(
    effect: DrinkEffect, strikes: Sequence[float]
) -> tuple[float, ...]:
    """効果中に翼が進化する時刻。3回まで。"""
    return tuple(
        t + _LAG
        for t in strikes
        if effect.start + POP <= t and t + _LAG < effect.end
    )[:_LAST]


def light(c: Color, k: float) -> Color:
    b, g, r = (int(v + (255 - v) * k) for v in c)
    return b, g, r


def foam(
    im: Image, dots: Sequence[tuple[float, float, float]], color: Color
) -> None:
    """丸の集まりをくっつけて、とろっとした厚みの泡として塗る。"""
    if not dots:
        return
    h, w = im.shape[:2]
    x0 = max(0, int(min(x - r for x, _, r in dots)) - 12)
    y0 = max(0, int(min(y - r for _, y, r in dots)) - 12)
    x1 = min(w, int(max(x + r for x, _, r in dots)) + 12)
    y1 = min(h, int(max(y + r for _, y, r in dots)) + 12)
    if x1 <= x0 or y1 <= y0:
        return
    g = np.zeros((y1 - y0, x1 - x0), np.float32)
    for x, y, r in dots:
        at = int((x - x0) * 16), int((y - y0) * 16)
        cv2.circle(g, at, int(r * 16), (1,), -1, cv2.LINE_AA, 4)

    def edge(q: Floats, s: float) -> Floats:
        soft = cv2.GaussianBlur(q, (0, 0), s)
        return np.clip((soft - 0.5) * 3 + 0.5, 0, 1).astype(np.float32)

    a = edge(g, 1.6)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
    rim = edge(cv2.dilate(g, kernel).astype(np.float32), 1.2)
    b, c = cv2.GaussianBlur(a, (0, 0), 4), np.array(color, np.float32)
    slope = cv2.Sobel(b, cv2.CV_32F, 1, 0)
    slope = slope + 1.6 * cv2.Sobel(b, cv2.CV_32F, 0, 1)
    shine = np.clip(slope * 1.1, -1, 1)[..., None]
    lay = c + np.clip(shine, 0, 1) * (255 - c) * 0.75
    lay = lay - np.clip(-shine, 0, 1) * c * 0.35
    v = im[y0:y1, x0:x1].astype(np.float32)
    v += (np.array((22, 18, 16), np.float32) - v) * (rim * 0.92)[..., None]
    v += (lay - v) * a[..., None]
    im[y0:y1, x0:x1] = v.clip(0, 255).astype(np.uint8)


class Wings:
    """翼の絵と、進化・消えるときの動き。座標は翼の付け根。"""

    def __init__(self, assets: DecorationAssets, us: Color) -> None:
        self._assets = assets
        self._us = us
        self._arts: dict[tuple[int, _Way], Image] = {}
        self._flaps: dict[tuple[int, int, float, bool], _Flap] = {}

    def draw(
        self,
        im: Image,
        level: int,
        since: float,
        at: tuple[float, float],
        size: float,
        beat: float,
        t: float,
    ) -> None:
        """since は進化してからの秒、beat は羽ばたいた時間（秒）。"""
        x, y = at
        shown, ghost = level, bool(level) and since < MORPH
        if ghost:
            if int(since / 0.045) % 2 == 0 and since < MORPH * 0.7:
                shown -= 1
            size *= 1 + 0.10 * since / MORPH
        elif level:
            size *= 1 + 0.16 * (1 - ease((since - MORPH) / 0.3))
        s, left, top = self._flap(shown, _phase(beat, level), size, ghost)
        if level and MORPH <= since < MORPH + _SPLASH:
            self._splash(im, since - MORPH, x, y, level)
        over(im, s, x - left, y - top)
        if level == _LAST and not ghost:
            for i, (dx, dy) in enumerate(
                ((225, -120), (-150, -150), (165, -20))
            ):  # ときどき大きく光る星
                v = (t * 0.8 + i * 0.37) % 1.0
                if v < 0.45:
                    r = 34 * np.sin(np.pi * v / 0.45)
                    _star(im, x + dx, y + dy, float(r), 20 * v)

    def leave(
        self,
        im: Image,
        u: float,
        level: int,
        at: tuple[float, float],
        beat: float,
        fallen: bool,
    ) -> None:
        """効果が切れてから u 秒。やられたときは、色が抜けて落ちる。"""
        x, y = at
        if fallen:
            _drop_feathers(im, u, x, 210, 14 + 5 * level)
        elif level == 0:
            _scatter(im, u, x, 210)
        elif level == 1:
            _swirl(im, u, x, 210, self._us)
        else:
            s, left, top = self._flap(level, _phase(beat, level), 0.42, False)
            go = _shatter if level == 2 else _ascend
            go(im, s, x - left, y - top, u)

    def _splash(
        self, im: Image, v: float, x: float, y: float, level: int
    ) -> None:
        if level < _LAST:  # インクがはじける
            r, count = np.random.default_rng(level), 26 + 8 * level
            far = ease(v / 0.32)
            angle, share = r.uniform(0, 6.28, count), r.uniform(0.5, 1, count)
            size = r.uniform(0.4, 1, count) * (26 + 6 * level)
            size *= 1 - v / _SPLASH
            dots = [
                (
                    x + float(np.cos(a)) * d * (90 + 210 * far),
                    y - 20 + float(np.sin(a)) * d * (60 + 120 * far),
                    float(s),
                )
                for a, d, s in zip(angle, share, size, strict=True)
                if s > 5
            ]
            foam(im, dots, self._us)
            return
        f = ease(v / 0.4)
        z = filled(520, 760, light(self._us, 0.7))
        ring = np.zeros((520, 760), np.uint8)
        cv2.ellipse(
            ring,
            (380, 260),
            (int(60 + 270 * f), int(40 + 180 * f)),
            0,
            0,
            360,
            (255,),
            max(1, int(26 * (1 - f))),
            cv2.LINE_AA,
        )
        z[..., 3] = cv2.GaussianBlur(ring, (0, 0), 3)
        over(im, z, x - 380, y - 300, 1 - f)
        for i in range(8):
            a = i / 8 * 2 * np.pi + 0.3
            _star(
                im,
                x + float(np.cos(a)) * (80 + 230 * f),
                y - 40 + float(np.sin(a)) * (50 + 140 * f),
                40 * (1 - v / _SPLASH),
                50 * v,
            )

    def _art(self, level: int, way: _Way) -> Image:
        """元の翼は白いまま。進化した翼は、チーム色を足す。"""
        if (level, way) in self._arts:
            return self._arts[level, way]
        x0, y0 = _ROOTS[way][level]
        rgb, alpha, _ = cut_out(self._assets.image(f"{_NAMES[level]}_{way}"))
        lum = rgb.mean(2, keepdims=True).astype(np.float32)
        c = np.clip((lum - 120) / 105, 0, 1) ** 0.8
        color = np.array((205, 180, 165), np.float32) * (1 - c) + 255 * c
        if level:
            y, x = np.mgrid[0 : rgb.shape[0], 0 : rgb.shape[1]].astype(
                np.float32
            )
            far = (np.hypot(x - x0, (y - y0) * 1.1) / 720)[..., None]
            if level == _LAST:
                color = self._armored(lum, far, way)
            else:
                ink = tint(np.clip(lum[..., 0] * 1.02, 0, 255), self._us)
                ink = ink * (0.55 + 0.55 * c)  # 羽根の境目を残す
                near, full = _INK[level]
                m = np.clip((far - near) / (full - near), 0, 1)
                color = color * (1 - m) + ink * m
        self._arts[level, way] = np.dstack([color.clip(0, 255), alpha]).astype(
            np.uint8
        )
        return self._arts[level, way]

    def _armored(self, lum: Floats, far: Floats, way: _Way) -> Floats:
        """羽はチーム色で先が白く抜け、鎧は銀のまま。"""
        q = np.clip((lum - 150) / 90, 0, 1)
        ink = np.array(self._us, np.float32) * (0.45 + 0.68 * q)
        tip = np.clip((far - 0.62) / 0.42, 0, 1) * 0.7
        ink = ink * (1 - tip) + 255 * (0.8 + 0.2 * q) * tip
        h, w = lum.shape[:2]
        left = np.array(_ARMOR[way], np.float32) * (w / 800)
        right = np.c_[w - left[:, 0], left[:, 1]]
        mask = np.zeros((h, w), np.uint8)
        for side in (left, right):
            cv2.fillPoly(mask, [side.astype(np.int32)], (255,), cv2.LINE_AA)
        m = blur(mask, 1.6)[..., None] / 255
        metal = np.clip((lum - 128) * 1.9 + 20, 30, 255)
        silver = metal * np.array((1.0, 0.97, 0.94), np.float32)
        return ink * (1 - m) + silver * m

    def _flap(self, level: int, phase: int, size: float, ghost: bool) -> _Flap:
        """羽ばたきの絵。上げた翼を縮めてから、下げた翼へ替える。"""
        key = level, phase, round(size, 2), ghost
        if key in self._flaps:
            return self._flaps[key]
        size = key[2]
        v = float(np.cos(phase / 16 * 2 * np.pi))
        up = v > -0.2
        tall = (
            0.45 + 0.55 * (v + 0.2) / 1.2
            if up
            else 0.55 + 0.45 * (-v - 0.2) / 0.8
        )
        if level == 2:  # 大きい翼は、ゆったり動かす
            tall = 0.72 + 0.28 * tall
        way: _Way = "up" if up else "down"
        s, (x, y) = self._art(level, way), _ROOTS[way][level]
        z = cv2.resize(
            s,
            None,
            fx=size * (1 + 0.06 * (1 - abs(v))),
            fy=size * 0.88 * tall,
            interpolation=cv2.INTER_AREA,
        ).astype(np.uint8)
        left = x * z.shape[1] / s.shape[1] + 26
        top = y * z.shape[0] / s.shape[0] + 26
        if ghost:
            z[..., :3] = 255
        z = sticker(z, 0, 6, 10)
        if level == _LAST:
            z, left, top = self._glowing(z), left + 30, top + 30
        if len(self._flaps) > 120:
            self._flaps.clear()
        self._flaps[key] = z, left, top
        return self._flaps[key]

    def _glowing(self, s: Image) -> Image:
        """チーム色の光をまとわせる。四方に30画素広がる。"""
        z = cv2.copyMakeBorder(
            s, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=(0, 0, 0, 0)
        ).astype(np.uint8)
        wide = cv2.dilate(z[..., 3], np.ones((9, 9), np.uint8))
        halo = filled(z.shape[0], z.shape[1], light(self._us, 0.45))
        halo[..., 3] = (blur(wide, 11) * 0.6).astype(np.uint8)
        over(halo, z, 0, 0)
        return halo


def _phase(beat: float, level: int) -> int:
    """羽ばたきの16コマのどれか。段階が上がるほど、ゆっくりになる。"""
    return int(beat * (1.25 - 0.13 * level) * 16) % 16


def _star(im: Image, x: float, y: float, r: float, degrees: float) -> None:
    if r < 3:
        return
    a = np.arange(8) * np.pi / 4 + np.radians(degrees)
    q = np.where(np.arange(8) % 2, r * 0.2, r)
    n = int(r * 1.6)
    yy, xx = np.mgrid[0 : 2 * n, 0 : 2 * n]
    glow = np.clip(1 - np.hypot(xx - n, yy - n) / n, 0, 1) ** 2.2 * 150
    z = filled(2 * n, 2 * n, (255, 255, 255))
    z[..., 3] = glow.astype(np.uint8)
    points = np.c_[
        x - int(x) + n + q * np.cos(a), y - int(y) + n + q * np.sin(a)
    ]
    cv2.fillPoly(
        z,
        [(points * 16).astype(np.int32)],
        (255, 255, 255, 255),
        cv2.LINE_AA,
        4,
    )
    over(im, z, int(x) - n, int(y) - n)


def _feather(size: float, body: Color, stem: Color) -> Image:
    q = filled(90, 60, body)
    axes = int(size * 0.3), int(size * 0.75)
    cv2.ellipse(q, (30, 45), axes, 0, 0, 360, (*body, 255), -1, cv2.LINE_AA)
    cv2.line(
        q,
        (30, 45 - int(size * 0.5)),
        (30, 45 + int(size * 0.85)),
        (*stem, 255),
        3,
        cv2.LINE_AA,
    )
    return q


def _put(
    im: Image, q: Image, turn: float, x: float, y: float, u: float
) -> None:
    s = rotate(sticker(q, 0, 4, 4), turn)
    fade = ease((FALL - u) / 0.35)
    over(im, s, x - s.shape[1] / 2, y - s.shape[0] / 2, fade)


def _scatter(im: Image, u: float, x: float, y: float) -> None:
    """翼のあった所から羽根が散る。"""
    r = np.random.default_rng(5)
    d = 1 - np.exp(-3 * u)
    for i in range(14):
        a, b, c = (float(v) for v in r.random(3))
        q = _feather(34 + 22 * b, (255, 252, 248), (190, 175, 165))
        side = 1 if i % 2 else -1
        px = x + side * (70 + 120 * a + 70 * d * c) + 14 * np.sin(u * 6 + i)
        py = y + 60 * (c - 0.5) - 70 * b * d + 230 * u * u * (0.5 + c)
        _put(im, q, 360 * a + 200 * u * (b - 0.5), px, py, u)


def _swirl(im: Image, u: float, x: float, y: float, color: Color) -> None:
    """チーム色の羽根が、渦を巻いて舞い上がる。"""
    r = np.random.default_rng(5)
    d = 1 - np.exp(-3 * u)
    for _ in range(26):
        a, b, c = (float(v) for v in r.random(3))
        size = 30 + 26 * b
        q = _feather(size, (255, 252, 248), (120, 110, 105))
        axes = int(size * 0.3), int(size * 0.75)
        cv2.ellipse(
            q, (30, 45), axes, 0, 200, 340, (*color, 255), -1, cv2.LINE_AA
        )
        w = a * 6.28 + 7.5 * u * (0.7 + 0.5 * b)
        far = (70 + 190 * d) * (0.6 + 0.4 * c)
        px = x + 40 * u + far * np.cos(w)
        py = y + 70 * (c - 0.5) + 0.42 * far * np.sin(w)
        py -= 230 * u * u * (0.6 + b)
        _put(im, q, float(np.degrees(-w)), px, py, u)


def _drop_feathers(
    im: Image, u: float, x: float, y: float, count: int
) -> None:
    """色が抜けて、ばさっと落ちる。"""
    r = np.random.default_rng(5)
    for i in range(count):
        a, b, c = (float(v) for v in r.random(3))
        gray = int(150 + 70 * c)
        q = _feather(30 + 26 * b, (gray, gray, gray), (120, 110, 105))
        side = 1 if i % 2 else -1
        px = x + side * (50 + 190 * a) + 22 * np.sin(u * 5 + i)
        py = y - 60 + 90 * c + 420 * u * u * (0.5 + 0.5 * b)
        _put(im, q, 360 * a + 120 * u * (b - 0.5), px, py, u)


def _ascend(im: Image, s: Image, x: float, y: float, u: float) -> None:
    """翼だけが大きく羽ばたいて、上へ飛び去る。"""
    h, w = s.shape[:2]
    v = max(0.0, u - 0.12)
    z = cv2.resize(
        s,
        None,
        fx=1 + 0.12 * v,
        fy=1 - 0.35 * float(np.sin(np.pi * min(1.0, v / 0.28))),
        interpolation=cv2.INTER_LINEAR,
    ).astype(np.uint8)
    sink = 40 * np.sin(np.pi * u / 0.2) if u < 0.2 else 0.0
    left = x - (z.shape[1] - w) / 2
    top = y + sink - 1500 * v**2.4 + (h - z.shape[0]) / 2
    over(im, z, left, top, ease((FALL - u) / 0.3))


def _shatter(im: Image, s: Image, x: float, y: float, u: float) -> None:
    """ガラスのように砕けて飛び散る。"""
    if u < 0.1:
        z, k = s.copy(), 0.7 if u > 0.05 else 0.3
        z[..., :3] = 255 - ((255 - z[..., :3]) * k).astype(np.uint8)
        over(im, z, x + 5 * float(np.sin(u * 120)), y)
        return
    v, (h, w) = u - 0.1, s.shape[:2]
    r, nx, ny = np.random.default_rng(3), 10, 5
    grid = (ny + 1, nx + 1)
    px = np.linspace(0, w, nx + 1)[None].repeat(ny + 1, 0)
    px = px + r.uniform(-0.35, 0.35, grid) * w / nx
    py = np.linspace(0, h, ny + 1)[:, None].repeat(nx + 1, 1)
    py = py + r.uniform(-0.35, 0.35, grid) * h / ny
    far, fade = 1 - np.exp(-3.2 * v), ease((FALL - u) / 0.4)
    for j in range(ny):
        for i in range(nx):
            c = ((j, i), (j, i + 1), (j + 1, i + 1), (j + 1, i))
            for three in ((0, 1, 2), (0, 2, 3)):
                p = np.array([(px[c[q]], py[c[q]]) for q in three])
                p = p.clip((0, 0), (w - 1, h - 1))
                x0, y0 = np.floor(p.min(0)).astype(int)
                x1, y1 = np.ceil(p.max(0)).astype(int) + 1
                piece = s[y0:y1, x0:x1].copy()
                turn, push, glint = (float(q) for q in r.random(3))
                if not piece.size or piece[..., 3].mean() < 8:
                    continue
                m = np.zeros(piece.shape[:2], np.uint8)
                corners = (p - (x0, y0)).round().astype(np.int32)
                cv2.fillPoly(m, [corners], (255,), cv2.LINE_AA)
                piece[..., 3] = cv2.multiply(piece[..., 3], m, scale=1 / 255)
                if glint > 0.75:
                    piece[..., :3] = 255 - (255 - piece[..., :3]) // 3
                z = rotate(piece, (turn - 0.5) * 700 * v)
                cx, cy = (float(q) for q in p.mean(0))
                qx = x + cx + (cx - w / 2) * (0.35 + push * 0.7) * far
                qy = y + cy + (cy - h * 0.7) * 0.8 * far
                qy += 380 * v * v * (0.5 + turn)
                left, top = qx - z.shape[1] / 2, qy - z.shape[0] / 2
                over(im, z, left, top, fade)
