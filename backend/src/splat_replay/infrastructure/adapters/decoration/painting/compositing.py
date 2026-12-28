"""合成の共通部品（重ね合わせ・縁取り・着色・動きの曲線）。"""

from __future__ import annotations

import math
from functools import lru_cache

import cv2
import numpy as np
from numpy.typing import NDArray

from splat_replay.domain.models.match_reading import clamp

Image = NDArray[np.uint8]
Floats = NDArray[np.floating]
Color = tuple[int, int, int]  # BGR


def blur(g: NDArray[np.generic], s: float) -> Floats:
    out: Floats = cv2.GaussianBlur(g.astype(np.float32), (0, 0), s).astype(
        np.float32
    )
    return out


def ellipse(n: int) -> Image:
    """丸い構造要素。"""
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (n, n)).astype(
        np.uint8
    )


def ease(x: float) -> float:
    x = clamp(x)
    return x * x * (3 - 2 * x)


def back(x: float) -> float:
    """行き過ぎて戻る登場カーブ。"""
    x = clamp(x) - 1
    return 1 + 2.9 * x**3 + 1.9 * x**2


def spring(t: float, freq: float = 5.0, damp: float = 6.0) -> float:
    if t < 0:
        return 0.0
    return math.exp(-damp * t) * math.sin(2 * math.pi * freq * t)


def over(
    im: Image, sprite: Image, x: float, y: float, opacity: float = 1.0
) -> None:
    """BGRA の sprite を、左上の座標で im に重ねる。"""
    x, y = round(x), round(y)
    h, w = sprite.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(im.shape[1], x + w), min(im.shape[0], y + h)
    if x0 >= x1 or y0 >= y1 or opacity <= 0:
        return
    s = sprite[y0 - y : y1 - y, x0 - x : x1 - x]
    r = im[y0:y1, x0:x1]
    if im.shape[2] == 4:
        a = s[..., 3].astype(np.float32) * (opacity / 255)
        below = r[..., 3].astype(np.float32) / 255
        rest = 1 - a
        o = a + below * rest
        color = s[..., :3] * triple(a)
        under = r[..., :3] * triple(below)
        under *= triple(rest)
        color += under
        color /= triple(np.maximum(o, 1e-3))
        r[..., :3] = color.clip(0, 255).astype(np.uint8)
        r[..., 3] = (o * 255).astype(np.uint8)
        return
    # 透けている外側は結果が変わらないので、計算しない
    left, top, wide, high = cv2.boundingRect(s[..., 3])
    if not wide:
        return
    inside = np.s_[top : top + high, left : left + wide]
    s, r = s[inside], r[inside]
    a = triple(s[..., 3].astype(np.float32) * (opacity / 255))
    mixed = mix(cv2.cvtColor(s, cv2.COLOR_BGRA2BGR), r, a)
    mixed += 0.5
    r[:] = mixed.astype(np.uint8)


def filled(h: int, w: int, color: Color) -> Image:
    """color で塗った、透明な BGRA。"""
    out = np.empty((h, w), np.uint32)
    out[:] = np.array((*color, 0), np.uint8).view(np.uint32)[0]
    return out.view(np.uint8).reshape(h, w, 4)


def triple(a: Floats) -> Floats:
    """1枚の割合を3色ぶんに並べる。色ごとに広げながら掛けるより速い。"""
    return cv2.merge((a, a, a)).astype(a.dtype, copy=False)


def mix(
    top: NDArray[np.generic], under: NDArray[np.generic], a: Floats
) -> Floats:
    """top * a + under * (1 - a)。a は triple で3色ぶんにしておく。

    計算の精度は a に合わせる。
    """
    out: Floats = top.astype(a.dtype)
    out *= a
    rest = 1 - a
    rest *= under
    out += rest
    return out


def scale(s: Image, k: float) -> Image:
    if abs(k - 1) < 1e-3:
        return s
    h, w = s.shape[:2]
    return cv2.resize(
        s,
        (max(1, round(w * k)), max(1, round(h * k))),
        interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR,
    ).astype(np.uint8)


def rotate(s: Image, degrees: float) -> Image:
    h, w = s.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), degrees, 1)
    c, n = abs(m[0, 0]), abs(m[0, 1])
    wide, tall = int(h * n + w * c), int(h * c + w * n)
    m[0, 2] += (wide - w) / 2
    m[1, 2] += (tall - h) / 2
    return cv2.warpAffine(s, m, (wide, tall), flags=cv2.INTER_LINEAR).astype(
        np.uint8
    )


def _soften(m: NDArray[np.generic]) -> Floats:
    return cv2.GaussianBlur(m.astype(np.float32), (0, 0), 0.9).astype(
        np.float32
    )


@lru_cache(32)
def _edges(
    data: bytes, shape: tuple[int, int], white: int, dark: int, shadow: int
) -> tuple[Floats, Image]:
    """透過の形だけで決まる、(白フチの割合, 縁と影を足した透過)。"""
    whole = np.frombuffer(data, np.uint8).reshape(shape)
    area = _reach(whole, white, dark, shadow)
    alpha = whole[area]
    w: Floats = alpha.astype(np.float32) / 255
    if white > 0:
        w = _soften(
            cv2.dilate(alpha, ellipse(2 * white + 1)) / np.float32(255)
        )
    k = w
    if dark > 0:
        # 白フチが無ければ、広げてから割っても同じ値になる
        wide = cv2.dilate(w if white > 0 else alpha, ellipse(2 * dark + 1))
        k = _soften(wide if white > 0 else wide / np.float32(255))
    blurred = cv2.GaussianBlur(k, (0, 0), shadow / 2)
    out = np.maximum(k, np.roll(blurred, shadow // 2, 0) * 0.45)
    if alpha.shape == shape:
        return w, (out * 255).astype(np.uint8)
    rim, edge = np.zeros(shape, np.float32), np.zeros(shape, np.uint8)
    rim[area], edge[area] = w, (out * 255).astype(np.uint8)
    return rim, edge


def _reach(
    alpha: Image, white: int, dark: int, shadow: int
) -> tuple[slice, slice]:
    """縁と影が届く範囲。その外は必ず透明なので、計算しない。"""
    h, w = alpha.shape
    x, y, wide, high = cv2.boundingRect(alpha)
    # 2回の軽いぼかしと、影のぼかしが届く幅に、影のずれを足したもの
    far = white + dark + 2 * 5 + 2 * shadow + 2 + shadow // 2
    left, right = max(0, x - far), min(w, x + wide + far)
    top, bottom = max(0, y - far), y + high + far
    if not wide or bottom > h:  # 影が下からはみ出すと、上へ回り込む
        top, bottom = 0, h
    return slice(top, bottom), slice(left, right)


_DARK = np.array((26, 18, 16), np.float32)


def _dark_sticker(s: Image, dark: int, shadow: int) -> Image:
    """白フチの無い sticker。色を混ぜるのは、半分透けた画素だけになる。"""
    p = dark + shadow * 2
    h, w = s.shape[0] + 2 * p, s.shape[1] + 2 * p
    alpha = np.zeros((h, w), np.uint8)
    inside = np.s_[p : h - p, p : w - p]
    alpha[inside] = s[..., 3]
    _, edge = _edges(alpha.tobytes(), (h, w), 0, dark, shadow)
    out = filled(h, w, (26, 18, 16))
    part = out[inside]
    a8 = s[..., 3]
    cv2.copyTo(s, (a8 == 255).astype(np.uint8), part)
    at = np.flatnonzero((a8 > 0) & (a8 < 255))
    a = a8.reshape(-1)[at].astype(np.float32)[:, None] / 255
    col = _DARK * (1 - a) + 255 * a
    col = col * (1 - a) + s.reshape(-1, 4)[at, :3] * a
    ys, xs = np.divmod(at, s.shape[1])
    part[ys, xs, :3] = col.astype(np.uint8)
    out[..., 3] = edge
    return out


def sticker(
    s: Image, white: int = 6, dark: int = 5, shadow: int = 14
) -> Image:
    """白フチ＋黒フチ＋落ち影。ゲーム内表示と同じ太い縁に合わせる。"""
    if white == 0 and dark + shadow > 0:
        return _dark_sticker(s, dark, shadow)
    p = white + dark + shadow * 2
    s = cv2.copyMakeBorder(
        s, p, p, p, p, cv2.BORDER_CONSTANT, value=(0, 0, 0, 0)
    ).astype(np.uint8, copy=False)
    alpha = s[..., 3]
    h, w = alpha.shape
    rim, edge = _edges(alpha.tobytes(), (h, w), white, dark, shadow)
    under = np.empty((h, w, 3), np.float32)
    under[:] = _DARK
    wide = triple(rim)
    col = under * (1 - wide)
    wide *= 255
    col += wide
    a = triple(alpha.astype(np.float32) / 255)
    col = mix(cv2.cvtColor(s, cv2.COLOR_BGRA2BGR), col, a)
    return cv2.merge((*cv2.split(col.astype(np.uint8)), edge)).astype(
        np.uint8, copy=False
    )


def shading(lum: NDArray[np.generic]) -> tuple[Floats, Floats]:
    """明度から決まる、(陰影, つや)。"""
    level = lum.astype(np.float32)
    k = np.clip(level / 192, 0, 1) ** 1.35
    return k, np.clip((level - 206) / 45, 0, 1) * 0.75


def colored(k: Floats, hi: Floats, col: Color) -> Floats:
    """shading の結果をチーム色にする。最後の軸に3色が並ぶ。"""
    out = np.empty((*k.shape, 3), np.float32)
    rest, shine = 1 - hi, 255 * hi
    for i, c in enumerate(col):
        v = k * np.float32(c)
        v *= 1.04
        np.clip(v, 0, 255, out=v)
        v *= rest
        v += shine
        out[..., i] = v
    return out


def tint(lum: NDArray[np.generic], col: Color) -> Floats:
    """明度→チーム色。陰影とつやを保つ。"""
    return colored(*shading(lum), col)


def fit(s: Image, wide: float) -> Image:
    if s.shape[1] <= wide:
        return s
    k = wide / s.shape[1]
    return cv2.resize(
        s, None, fx=k, fy=k, interpolation=cv2.INTER_AREA
    ).astype(np.uint8)


def pop(
    im: Image, s: Image, x: float, y: float, age: float, left: float
) -> None:
    """左上をそろえて弾んで出し、終わりは左へすっと引く。"""
    k = max(0.05, back(age / 0.18)) if age < 0.18 else 1.0
    z = s
    if k != 1:
        z = cv2.resize(
            s, None, fx=k, fy=k, interpolation=cv2.INTER_LINEAR
        ).astype(np.uint8)
    out = ease(1 - left / 0.14) if left < 0.14 else 0.0
    over(im, z, x - 60 * out, y + (s.shape[0] - z.shape[0]) / 2, 1 - out)
