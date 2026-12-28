"""ソマルの舌とインク玉。原画の舌の色と丸みに合わせ、立体として塗る。"""

from __future__ import annotations

import cv2
import numpy as np

from .compositing import Color, Floats, Image

# 原画の舌の画素を暗い順に並べて拾った色（BGR）。最後の2つは縁の光とつや
_RAMP = np.array(
    [
        (48, 46, 120),
        (63, 71, 195),
        (81, 87, 200),
        (93, 102, 216),
        (108, 114, 224),
        (136, 145, 239),
        (205, 212, 252),
    ],
    np.float32,
)
_STOP = np.array([0, 0.18, 0.38, 0.55, 0.74, 0.9, 1.0], np.float32)
_LIGHT = np.array([-0.38, -0.62, 0.69], np.float32)  # 体と同じ左上手前の光
_Q = 2


def _ramp(v: Floats) -> Floats:
    return np.dstack([np.interp(v, _STOP, _RAMP[:, i]) for i in range(3)])


def smooth(p: Floats) -> Floats:
    """折れ線を約1.5pxの等間隔に取り直し、角をならす。"""
    d = np.r_[0, np.cumsum(np.hypot(*np.diff(p, axis=0).T))]
    s = np.linspace(0, d[-1], max(12, int(d[-1] / 1.5)))
    q = np.stack([np.interp(s, d, p[:, i]) for i in (0, 1)], 1)
    e = np.pad(q, ((6, 6), (0, 0)), mode="reflect", reflect_type="odd")
    g = np.hanning(15)[1:-1]
    return np.stack(
        [np.convolve(e[:, i], g / g.sum(), "valid") for i in (0, 1)], 1
    )


def tube(h: int, w: int, pts: Floats, rad: Floats, root: float) -> Image:
    """中心線と太さから丸みのある舌を描く。root は口の影が残る長さ(px)。"""
    lay = np.zeros((h, w, 4), np.uint8)
    m = rad.max() + 3
    x0, y0 = np.maximum((pts.min(0) - m).astype(int), 0)
    x1, y1 = np.minimum((pts.max(0) + m).astype(int) + 1, (w, h))
    if x1 <= x0 or y1 <= y0:
        return lay
    grid = np.mgrid[y0 * _Q : y1 * _Q, x0 * _Q : x1 * _Q]
    y, x = grid.astype(np.float32) / _Q
    best = np.full(x.shape, 1e9, np.float32)
    idx = np.zeros(x.shape, np.int32)
    for i, ((px, py), r) in enumerate(zip(pts, rad, strict=True)):
        a0 = max(0, int((px - r - 3 - x0) * _Q))
        a1 = int((px + r + 3 - x0) * _Q) + 1
        b0 = max(0, int((py - r - 3 - y0) * _Q))
        b1 = int((py + r + 3 - y0) * _Q) + 1
        d = np.hypot(x[b0:b1, a0:a1] - px, y[b0:b1, a0:a1] - py) / r
        u = d < best[b0:b1, a0:a1]
        best[b0:b1, a0:a1][u] = d[u]
        idx[b0:b1, a0:a1][u] = i
    tan = np.gradient(pts, axis=0)
    tan = tan / np.maximum(np.hypot(*tan.T), 1e-6)[:, None]
    # 点の並びが筋に見えないよう、中心線に垂直な向きだけで丸みを決める
    r = cv2.GaussianBlur(rad[idx].astype(np.float32), (0, 0), 2.0)
    dx, dy = x - pts[idx, 0], y - pts[idx, 1]
    slip = dx * tan[idx, 0] + dy * tan[idx, 1]
    slip = np.where((idx == 0) | (idx == len(pts) - 1), 0, slip)
    nx = (dx - slip * tan[idx, 0]) / r
    ny = (dy - slip * tan[idx, 1]) / r
    best = np.hypot(nx, ny)
    q = np.clip(best, 0, 1)
    nz = np.sqrt(1 - 0.94 * q**2)
    lam = nx * _LIGHT[0] + ny * _LIGHT[1] + nz * _LIGHT[2]
    v = 0.17 + 0.62 * lam
    side = nx * -tan[idx, 1] + ny * tan[idx, 0]
    # 真ん中の浅い溝・縁の光・つや
    v -= 0.07 * np.exp(-(((side - 0.12) / 0.13) ** 2)) * (1 - q**4)
    v += 0.16 * np.clip((q - 0.80) / 0.2, 0, 1) * (ny < 0.2)
    v += 0.34 * np.clip(lam - 0.93, 0, 1) / 0.07 * 0.6
    along = np.r_[0, np.cumsum(np.hypot(*np.diff(pts, axis=0).T))][idx]
    v *= 0.62 + 0.38 * np.clip(along / max(root, 1e-3), 0, 1)
    a = np.clip((1 - best) * r * _Q + 0.5, 0, 1)
    out = np.dstack([_ramp(np.clip(v, 0, 1)) * a[..., None], a * 255])
    out = cv2.resize(
        out.astype(np.float32),
        (int(x1 - x0), int(y1 - y0)),
        interpolation=cv2.INTER_AREA,
    ).astype(np.float32)
    al = out[..., 3:] / 255
    out[..., :3] /= np.maximum(al, 1e-3)
    lay[y0:y1, x0:x1] = out.clip(0, 255).astype(np.uint8)
    return lay


def ball(r: float, col: Color) -> Image:
    """インク玉。体と同じ光で、チーム色のつやのある玉にする。"""
    n = int(r + 3) * 2
    grid = np.mgrid[0 : n * 4, 0 : n * 4].astype(np.float32)
    y, x = (grid + 0.5) / 4 - n / 2
    nx, ny = x / r, y / r
    q = np.hypot(nx, ny)
    nz = np.sqrt(np.clip(1 - q**2, 0, 1))
    lam = np.clip(nx * _LIGHT[0] + ny * _LIGHT[1] + nz * _LIGHT[2], 0, 1)
    im = np.array(col, np.float32) * (0.46 + 0.66 * lam[..., None])
    # 下からの照り返し
    glow = 0.28 * np.clip((q - 0.78) / 0.2, 0, 1) * (ny > 0)
    im += (255 - im) * glow[..., None]
    shine = -(((nx + 0.34) / 0.24) ** 2 + ((ny + 0.44) / 0.15) ** 2)
    hi = np.exp(shine)[..., None]
    im = im.clip(0, 255) * (1 - 0.92 * hi) + 255 * 0.92 * hi
    a = np.clip((1 - q) * r * 4 + 0.5, 0, 1)
    out = cv2.resize(
        np.dstack([im * a[..., None], a * 255]).astype(np.float32),
        (n, n),
        interpolation=cv2.INTER_AREA,
    ).astype(np.float32)
    out[..., :3] /= np.maximum(out[..., 3:] / 255, 1e-3)
    return out.clip(0, 255).astype(np.uint8)
