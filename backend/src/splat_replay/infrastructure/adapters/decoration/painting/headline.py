"""見出しと字幕の文字。チーム色の形を敷いて、太い縁取りの文字を載せる。"""

from __future__ import annotations

import colorsys
from collections.abc import Callable
from typing import Literal

import cv2
import numpy as np
from PIL import Image as PILImage
from PIL import ImageDraw, ImageFont

from .compositing import Color, Floats, Image

Role = Literal["us", "them", "key", "two"]  # two は2色の塗り分け
Row = tuple[str, int, Role]  # 文字, 大きさ, 役割
Box = tuple[float, float, float, float]  # 左, 上, 右, 下
FontLoader = Callable[[int], ImageFont.FreeTypeFont]

INK: Color = (24, 18, 16)
_WHITE: Color = (255, 255, 255)
_YELLOW: Color = (60, 235, 255)
_TILT = 0.045  # 見出しの右上がり
_MARGIN = 90
_SEED = 5


def _hsv(c: Color) -> tuple[float, float, float]:
    return colorsys.rgb_to_hsv(c[2] / 255, c[1] / 255, c[0] / 255)


def tidy(c: Color) -> Color:
    """録画から測ったチーム色を、見出しに使える明るさへ整える。"""
    h, s, v = _hsv(c)
    r, g, b = colorsys.hsv_to_rgb(h, s, max(v, 0.84))
    return round(b * 255), round(g * 255), round(r * 255)


def _key_color(us: Color, them: Color) -> Color:
    """数字に使う目立つ色。チーム色が黄色に近い試合では白に替える。"""
    y = _hsv(_YELLOW)[0]
    distances = [abs(_hsv(c)[0] - y) for c in (us, them)]
    near = min(min(d, 1 - d) for d in distances)
    return _WHITE if near < 34 / 360 else _YELLOW


def _noise(seed: int, n: int, smooth: float) -> Floats:
    v = np.random.default_rng(seed).normal(size=(n, 1)).astype(np.float32)
    v = cv2.GaussianBlur(v, (1, int(smooth * 6) | 1), smooth)[:, 0]
    return v / (np.abs(v).max() + 1e-6)


def _polygon(pts: list[tuple[float, float]], w: int, h: int) -> Floats:
    m = np.zeros((h, w), np.uint8)
    corners = np.round(np.array(pts) * 16).astype(np.int32)
    cv2.fillPoly(m, [corners], (255,), cv2.LINE_AA, 4)
    return m.astype(np.float32) / 255


def _brush(q: Box, w: int, h: int, seed: int) -> Floats:
    x0, y0, x1, y1 = q
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    line, fine = _noise(seed, h, 9), _noise(seed + 1, h, 1.6)
    wave = _noise(seed + 2, w, 60)
    left = x0 + 26 * line + 20 * fine
    right = x1 + 48 * line[::-1] + 34 * fine[::-1]
    m = np.clip(x - left[:, None], 0, 1) * np.clip(right[:, None] - x, 0, 1)
    m *= np.clip(y - (y0 + 9 * wave[None]), 0, 1)
    m *= np.clip((y1 + 5 * wave[None]) - y, 0, 1)
    f = np.clip((x - x0) / max(1.0, x1 - x0), 0, 1)
    hair = np.roll(fine, 211 % h)[:, None]
    hair = hair + 0.35 * np.sin(x / 170 + line[:, None] * 5)
    return m * (1 - np.clip((hair - (1.12 - 0.80 * 0.75 * f**2.2)) * 7, 0, 1))


def _slant(q: Box, w: int, h: int, seed: int) -> Floats:
    x0, y0, x1, y1 = q
    k = (y1 - y0) * 0.16
    pts = [(x0 - k, y1), (x0 + k, y0), (x1 + k, y0), (x1 - k, y1)]
    return _polygon(pts, w, h)


def _tape(q: Box, w: int, h: int, seed: int) -> Floats:
    x0, y0, x1, y1 = q
    r = np.random.default_rng(seed)
    ys = [float(y) for y in np.linspace(y0, y1, 9)]
    a = [
        (x0 - 14 + 24 * (k % 2) + r.uniform(-5, 5), y)
        for k, y in enumerate(ys)
    ]
    b = [
        (x1 + 14 - 24 * (k % 2) + r.uniform(-5, 5), y)
        for k, y in enumerate(ys)
    ]
    return _polygon(a + b[::-1], w, h)


def _ribbon(q: Box, w: int, h: int, seed: int) -> Floats:
    x0, y0, x1, y1 = q
    c, t = (y0 + y1) / 2, (y1 - y0) * 0.24
    pts = [
        (x0 - 1.6 * t, y0),
        (x1 + 1.6 * t, y0),
        (x1 + 0.4 * t, c),
        (x1 + 1.6 * t, y1),
        (x0 - 1.6 * t, y1),
        (x0 - 0.4 * t, c),
    ]
    return _polygon(pts, w, h)


SHAPES = (_brush, _slant, _ribbon, _tape)


def _layers(
    rows: tuple[Row, ...], shape: int, font: FontLoader, right: bool
) -> tuple[Floats, list[Floats], Floats]:
    """(暗い縁, 行ごとの敷く形, 文字)。"""
    boxes, wide = [], 0.0
    for text, size, _ in rows:
        x0, top, x1, bottom = font(size).getbbox(text)
        pad = max(12.0, size * 0.10)
        boxes.append((x1 - x0, bottom - top, x0, top, pad))
        wide = max(wide, x1 - x0 + 2 * size * 0.22)
    w = int(wide + 2 * _MARGIN)
    h = int(sum(b[1] + 2 * b[4] + 6 for b in boxes) + 2 * _MARGIN)
    canvas = PILImage.new("RGBA", (w, h), (0, 0, 0, 0))
    draw, marks, y = ImageDraw.Draw(canvas), [], float(_MARGIN)
    for i, ((text, size, role), box) in enumerate(
        zip(rows, boxes, strict=True)
    ):
        tw, th, x0, top, py = box
        px = size * 0.22
        x = w - _MARGIN - px - tw if right else _MARGIN + px
        area = (x - px, y, x + tw + px, y + th + 2 * py)
        marks.append(SHAPES[shape](area, w, h, _SEED + 7 * i))
        at, f = (x - x0, y + py - top), font(size)
        if role != "key":
            draw.text(
                at,
                text,
                font=f,
                fill=INK[::-1],
                stroke_width=max(9, size // 15),
                stroke_fill=INK[::-1],
            )
        ink = INK if role == "key" else _WHITE
        draw.text(at, text, font=f, fill=ink[::-1])
        y += th + 2 * py + 6
    rim = cv2.dilate(np.maximum.reduce(marks), np.ones((11, 11)))
    rim = cv2.GaussianBlur(rim, (0, 0), 1.5)
    # 背景が同じ色でも沈まない暗い縁
    rim = np.maximum(rim, np.roll(rim, (8, 6), (0, 1)))
    letters = np.asarray(canvas)[..., [2, 1, 0, 3]].astype(np.float32)
    return rim[..., None], [m[..., None] for m in marks], letters


def _split(w: int, h: int, us: Color, them: Color) -> Floats:
    """左が自チーム、右が相手の、斜めの塗り分け。"""
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    edge = _MARGIN + (w - 2 * _MARGIN) * 0.5 - (y - h / 2) * 0.32
    ours, theirs = np.array(us, np.float32), np.array(them, np.float32)
    two = np.where((x < edge)[..., None], ours, theirs)
    return np.where((np.abs(x - edge) < 6)[..., None], 255, two)


def headline(
    rows: tuple[Row, ...],
    us: Color,
    them: Color,
    shape: int,
    font: FontLoader,
    *,
    right: bool = False,
) -> Image:
    """見出し（BGRA）。shape は SHAPES の番号。right なら右寄せ。"""
    rim, marks, letters = _layers(rows, shape, font, right)
    h, w = rim.shape[:2]
    us, them = tidy(us), tidy(them)
    colors: dict[Role, Floats] = {
        "us": np.array(us, np.float32),
        "them": np.array(them, np.float32),
        "key": np.array(_key_color(us, them), np.float32),
    }
    if any(row[2] == "two" for row in rows):
        colors["two"] = _split(w, h, us, them)
    c = np.zeros((h, w, 3), np.float32) + np.array(INK, np.float32)
    a = rim
    for m, row in zip(marks, rows, strict=True):
        c = c * (1 - m) + colors[row[2]] * m
        a = np.maximum(a, m)
    ta = letters[..., 3:] / 255
    out = np.dstack(
        [c * (1 - ta) + letters[..., :3] * ta, np.maximum(a, ta) * 255]
    )
    out = out.clip(0, 255).astype(np.uint8)
    up = int(_TILT * w)
    tilt = np.array([[1, 0, 0], [-_TILT, 1, up]], np.float32)
    return cv2.warpAffine(
        out, tilt, (w, h + up), flags=cv2.INTER_LINEAR
    ).astype(np.uint8)
