"""登場・リザルト・スペシャルで使う文字。"""

from __future__ import annotations

from functools import lru_cache

import cv2
import numpy as np
from PIL import Image as PILImage
from PIL import ImageDraw

from .compositing import Color, Image, over
from .headline import INK, FontLoader

WHITE: Color = (255, 255, 255)
KEY: Color = (60, 214, 255)
_DARK = (16, 18, 26, 255)
_LYING = "ー〜・-…"  # 縦書きで寝かせる字
_CORNER = "、。ッャュョァィゥェォ"  # 縦書きで右に寄せる字


def _bgra(im: PILImage.Image) -> Image:
    return np.asarray(im)[..., [2, 1, 0, 3]].copy()


@lru_cache(200)
def words(
    font: FontLoader,
    text: str,
    size: int,
    drop: Color | None = None,
    fill: Color = WHITE,
    stroke: int = 0,
    skew: float = -0.06,
) -> Image:
    """ゲーム内の通知に寄せた、極太の文字とチーム色の落とし。"""
    stroke = stroke or max(5, size // 9)
    f = font(size)
    x0, y0, x1, y1 = f.getbbox(text, stroke_width=stroke)
    d = size // 12 if drop else 0
    w, h = round(x1 - x0 + d + 30), round(y1 - y0 + d + 30)
    im = PILImage.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(im)
    at, low = (15 - x0, 15 - y0), (15 - x0 + d, 15 - y0 + d)
    for spot in (low, at) if drop else (at,):
        draw.text(
            spot,
            text,
            font=f,
            fill=_DARK,
            stroke_width=stroke,
            stroke_fill=_DARK,
        )
    if drop:
        draw.text(low, text, font=f, fill=(*drop[::-1], 255))
    draw.text(at, text, font=f, fill=(*fill[::-1], 255))
    m = np.array([[1, 0, 0], [skew, 1, abs(skew) * w]], np.float32)
    size_ = (w, int(h + abs(skew) * w))
    return cv2.warpAffine(_bgra(im), m, size_, flags=cv2.INTER_LINEAR).astype(
        np.uint8
    )


@lru_cache(200)
def plain(font: FontLoader, text: str, size: int, color: Color = INK) -> Image:
    """縁のない文字。"""
    f = font(size)
    x0, y0, x1, y1 = f.getbbox(text)
    im = PILImage.new(
        "RGBA", (round(x1 - x0 + 4), round(y1 - y0 + 4)), (*color[::-1], 0)
    )
    ImageDraw.Draw(im).text(
        (2 - x0, 2 - y0), text, font=f, fill=(*color[::-1], 255)
    )
    return _bgra(im)


@lru_cache(60)
def block(
    font: FontLoader, text: str, size: int, color: Color, deep: int
) -> Image:
    """奥行きのある立体の数字。"""
    f = font(size)
    x0, y0, x1, y1 = f.getbbox(text, stroke_width=10)
    im = PILImage.new(
        "RGBA",
        (round(x1 - x0 + deep + 8), round(y1 - y0 + deep + 8)),
        (0, 0, 0, 0),
    )
    d = ImageDraw.Draw(im)
    dark = (*INK[::-1], 255)
    for i in range(deep, 0, -1):
        k = 0.34 + 0.22 * (1 - i / deep)
        b, g, r = (int(v * k) for v in color)
        c = dark if i > deep - 7 else (r, g, b, 255)
        d.text(
            (4 - x0 + i * 0.55, 4 - y0 + i),
            text,
            font=f,
            fill=c,
            stroke_width=10,
            stroke_fill=c,
        )
    d.text(
        (4 - x0, 4 - y0),
        text,
        font=f,
        fill=(255, 255, 255, 255),
        stroke_width=10,
        stroke_fill=dark,
    )
    return _bgra(im)


@lru_cache(64)
def column(
    font: FontLoader,
    text: str,
    size: int,
    color: Color = INK,
    step: float = 1.0,
) -> Image:
    """縦書き。"""
    cells: list[Image] = []
    for c in text:
        g = plain(font, c, size, color)
        if c in _LYING:
            g = cv2.rotate(g, cv2.ROTATE_90_CLOCKWISE).astype(np.uint8)
        q = np.zeros((round(size * step), round(size * 1.12), 4), np.uint8)
        y = 0 if c in "、。" else (q.shape[0] - g.shape[0]) / 2
        room = q.shape[1] - g.shape[1]
        over(q, g, room if c in _CORNER else room / 2, y)
        cells.append(q)
    return np.vstack(cells).astype(np.uint8)
