"""ソマル: 画面に住むカメレオン。試合の状況だけから毎コマの姿を決める。"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Callable, Sequence

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import MatchReading, clamp
from splat_replay.domain.services.match_climax import ClimaxPlan

from ..assets import DecorationAssets
from .compositing import (
    Color,
    Floats,
    Image,
    back,
    ease,
    colored,
    ellipse,
    over,
    spring,
    sticker,
    shading,
    triple,
)
from .ink import InkArt
from .tongue import ball, smooth, tube

Cels = list[tuple[int, float]]  # 描くコマと割合
Mouth = tuple[float, tuple[int, ...]]  # 話し始めと、1/15秒ごとの口の開き

SPRITE = 0.66  # 原画の縮小率
SIZE = 0.47  # 動画の原寸に対する表示倍率
AIM = 0.42  # 着弾の何秒前から狙い始めるか
_PAD = 30  # sticker(0, 6, 12) が足す余白
_TIP = (640, 220)  # 舌の着弾点。進行線より下、通知より上
TONGUE_OUT = 77  # 舌を出しているコマ
_BALL = 17
_HEAD = 310  # 目を探す行数。y < 330 の行に、広げてぼかす分を足したもの
_MARGIN = 45  # 目を探す処理と縁のぼかしが、見える範囲の外から影響を受ける幅
_EDGE = 9  # 2色の境目の、光る縁の幅
_SKINS = 24  # 覚えておく姿勢の数（1つ約8MB）
# そのコマの舌の中心線と上唇の下端（原寸）。舌は上唇より下にだけ描く
_ROOT = np.array([(415, 404), (452, 408), (495, 420), (540, 428)], float)
_LIP = np.array(
    [(340, 366), (400, 374), (450, 373), (500, 366), (530, 357), (556, 340)],
    float,
)
_SPLASH = 1.35  # 逆転の飛沫が出ている秒数
_SAD = ("lost", "lose", "pinch")

_Outline = list[tuple[int, int]]
_SIT: _Outline = [
    (208, 360),
    (296, 360),
    (296, 398),
    (291, 425),
    (280, 446),
    (248, 454),
    (222, 438),
    (219, 400),
]
_SIT2: _Outline = [
    (212, 360),
    (298, 360),
    (298, 398),
    (292, 425),
    (280, 448),
    (250, 456),
    (226, 438),
    (222, 402),
]
_BELLY_BOX = (190, 325, 325, 480)  # お腹を描き直す範囲（左, 上, 右, 下）
# 座り姿勢で、両腕の間に見えるお腹の輪郭。コマ番号: (効かせる度合い, 8点)
_BELLY: dict[int, tuple[float, _Outline]] = {
    48: (1, _SIT),
    72: (1, _SIT),
    77: (
        1,
        [
            (210, 368),
            (298, 368),
            (298, 400),
            (292, 426),
            (280, 446),
            (250, 454),
            (224, 438),
            (221, 402),
        ],
    ),
    149: (1, _SIT),
    150: (
        1,
        [
            (212, 368),
            (296, 368),
            (298, 402),
            (292, 428),
            (280, 450),
            (250, 458),
            (226, 440),
            (214, 412),
        ],
    ),
    151: (
        1,
        [
            (212, 380),
            (298, 380),
            (301, 408),
            (294, 432),
            (280, 453),
            (250, 460),
            (236, 430),
            (216, 412),
        ],
    ),
    152: (
        0.5,
        [
            (215, 380),
            (295, 380),
            (295, 405),
            (288, 425),
            (275, 450),
            (245, 460),
            (238, 430),
            (225, 405),
        ],
    ),
    153: (
        0,
        [
            (215, 380),
            (295, 380),
            (295, 405),
            (288, 425),
            (275, 450),
            (245, 460),
            (238, 430),
            (225, 405),
        ],
    ),
    318: (
        0,
        [
            (215, 340),
            (298, 340),
            (300, 375),
            (298, 405),
            (285, 440),
            (245, 455),
            (228, 425),
            (215, 380),
        ],
    ),
    321: (
        1,
        [
            (215, 345),
            (298, 345),
            (300, 380),
            (298, 410),
            (285, 440),
            (245, 455),
            (228, 425),
            (215, 385),
        ],
    ),
    324: (
        1,
        [
            (214, 350),
            (298, 350),
            (299, 385),
            (294, 418),
            (282, 440),
            (248, 450),
            (226, 425),
            (217, 392),
        ],
    ),
    327: (
        1,
        [
            (216, 355),
            (298, 355),
            (298, 390),
            (293, 420),
            (280, 445),
            (250, 452),
            (226, 432),
            (220, 397),
        ],
    ),
    331: (1, _SIT2),
    345: (1, _SIT2),
}


def _belly(lum: Floats, n: float, left: int, top: int) -> Floats:
    """原画のお腹の横じわは着色すると胸板に見えるので、丸い陰影に替える。

    left, top は、lum の左上の原画での位置。
    """
    keys = list(_BELLY)
    i = bisect_right(keys, n) - 1
    if i < 0 or n > keys[-1]:
        return lum
    a, b = keys[i], keys[min(i + 1, len(keys) - 1)]
    f = (n - a) / (b - a) if b > a else 0
    strength = _BELLY[a][0] * (1 - f) + _BELLY[b][0] * f
    if strength <= 0:
        return lum
    pts = np.array(_BELLY[a][1]) * (1 - f) + np.array(_BELLY[b][1]) * f
    x0, y0, x1, y1 = _BELLY_BOX
    m = np.zeros((y1 - y0, x1 - x0), np.uint8)
    corners = np.round((pts - (x0, y0)) * 16).astype(np.int32)
    cv2.fillPoly(m, [corners], (255,), cv2.LINE_AA, 4)
    w = m.astype(np.float32) / 255
    area = np.s_[y0 - top : y1 - top, x0 - left : x1 - left]
    c = lum[area]
    y, x = np.mgrid[-1 : 1 : (y1 - y0) * 1j, -1 : 1 : (x1 - x0) * 1j]
    q = np.stack([np.ones_like(x), x, y, x * x, x * y, y * y], -1)
    inside = w > 0.5
    fit = q @ np.linalg.lstsq(q[inside], c[inside], rcond=None)[0]
    grain = c - cv2.GaussianBlur(c, (0, 0), 1.6)  # うろこの凹凸は残す
    w = cv2.GaussianBlur(w, (0, 0), 5) * strength
    out = lum.copy()
    out[area] = c * (1 - w) + (fit + grain) * w
    return out


def ink_line(x: Floats, fill: float, t: float) -> Floats:
    """自チーム色が満ちている高さ。波打たせる。"""
    level = 735 - fill * 610 - 240 * clamp((fill - 0.93) / 0.07)
    return level + 13 * np.sin(x / 47 + t * 6) + 7 * np.sin(x / 21 - t * 9)


def _two_tone(us: Floats, them: Floats, below: Floats, fill: float) -> Floats:
    """2色で塗った絵を、境目で混ぜる。below は、境目から下への距離。"""
    m = np.clip(below / 7 + 0.5, 0, 1)[:, None]
    col = them * (1 - m) + us * m
    if not 0.02 < fill < 0.98:
        return col
    edge = np.clip(1 - np.abs(below) / _EDGE, 0, 1)[:, None] * 0.55
    return col * (1 - edge) + 255 * edge


class Skin:
    """塗る前のソマル。明るさや、元の色を残す所など、塗り分けで変わらない値。

    見える画素とそのすぐ外だけを、行の順に1列に並べて持つ。
    """

    def __init__(
        self,
        lum: Floats,
        kept: Floats,
        rgb: Floats,
        alpha: Image,
        xs: Floats,
        ys: Floats,
        frame: tuple[int, int, int, int] | None = None,
    ) -> None:
        """xs, ys は、境目の波を決める座標（列ごと・行ごと）。

        frame は、渡した絵が全体の一部のときの (左, 上, 全体の幅, 全体の高さ)。
        """
        h, w = self._shape = lum.shape
        self._frame = frame or (0, 0, w, h)
        self._alpha = alpha
        # 後で縮めるときに混ざる分だけ、外側も塗る
        near = cv2.dilate(alpha, np.ones((11, 11), np.uint8))
        self._at = np.flatnonzero(near)
        rows, self._columns = np.divmod(self._at, lum.shape[1])
        self._starts = np.searchsorted(rows, np.arange(len(ys) + 1))
        self._xs, self._ys = xs, ys
        self._y = ys[rows]
        self._shade = shading(lum.reshape(-1)[self._at])
        keep = kept.reshape(-1)[self._at][:, None]
        self._rest = np.repeat(1 - keep, 3, 1)
        self._own = rgb.reshape(-1, 3).take(self._at, 0) * keep
        self._whole: dict[Color, Image] = {}

    def _mixed(self, col: Floats, part: slice) -> Image:
        out = col * self._rest[part]
        out += self._own[part]
        return out.clip(0, 255).astype(np.uint8)

    def _plain(self, color: Color) -> Image:
        """全体を1色で塗ったもの（BGRA。透過は入れない）。"""
        if color not in self._whole:
            k, hi = self._shade
            col = colored(k, hi, color).astype(self._y.dtype)
            h, w = self._shape
            whole = np.zeros((h * w, 4), np.uint8)
            whole[self._at, :3] = self._mixed(col, np.s_[:])
            self._whole[color] = whole.reshape(h, w, 4)
        return self._whole[color]

    def paint(self, fill: float, t: float, us: Color, them: Color) -> Image:
        """足元から fill の高さまでを us、残りを them で塗る（BGRA）。"""
        line = ink_line(self._xs, fill, t)
        # 色が混ざるのは境目の帯だけ。帯の外は、どちらか1色になる
        ends = (
            np.searchsorted(self._ys, line.min() - _EDGE),
            np.searchsorted(self._ys, line.max() + _EDGE, "right"),
        )
        a, b = (int(self._starts[row]) for row in ends)
        h, w = self._shape
        left, up, wide, high = self._frame
        whole = np.zeros((high, wide, 4), np.uint8)
        out = whole[up : up + h, left : left + w]
        top, bottom = (int(row) for row in ends)
        if a:
            out[:top] = self._plain(them)[:top]
        if b < len(self._at):
            out[bottom:] = self._plain(us)[bottom:]
        out[..., 3] = self._alpha
        if a < b:
            band = np.s_[a:b]
            k, hi = (v[band] for v in self._shade)
            col = _two_tone(
                colored(k, hi, us),
                colored(k, hi, them),
                self._y[band] - line[self._columns[band]],
                fill,
            )
            ys, xs = np.divmod(self._at[band], w)
            out[ys, xs, :3] = self._mixed(col, band)
        return whole


def _seen(character: Image, cels: Cels) -> tuple[int, int, int, int]:
    """見える範囲（左, 上, 右, 下）。目を探す処理が届く分だけ広げる。"""
    height, width = character.shape[1:3]
    x0, y0, x1, y1 = _BELLY_BOX
    for i, _ in cels:
        x, y, w, h = cv2.boundingRect(
            np.ascontiguousarray(character[i][..., 3])
        )
        if w:
            x0, y0 = min(x0, x), min(y0, y)
            x1, y1 = max(x1, x + w), max(y1, y + h)
    return (
        max(0, x0 - _MARGIN),
        max(0, y0 - _MARGIN),
        min(width, x1 + _MARGIN),
        min(height, y1 + _MARGIN),
    )


def _rows(h: int) -> Floats:
    # 上70行はトサカの継ぎ足し分
    return np.arange(h, dtype=np.float32) / SPRITE - 70


def _prepare_skin(character: Image, cels: Cels) -> Skin:
    height, width = character.shape[1:3]
    left, top, right, bottom = _seen(character, cels)
    area = np.s_[top:bottom, left:right]
    z = character[cels[0][0]][area].astype(np.float32) * cels[0][1]
    for i, w in cels[1:]:
        z += character[i][area].astype(np.float32) * w
    rgb, a, keep = z[..., :3], z[..., 3], z[..., 4] / 255
    mean = (z[..., 0] + z[..., 1] + z[..., 2]) / 3
    lum = _belly(mean, sum(i * w for i, w in cels), left, top)
    y = _rows(height)[top:bottom, None]
    # 白目は白のまま残す: 目の周辺だけ、明るい無彩色を保護する
    eye, pupil = np.zeros_like(lum), np.zeros_like(lum)
    head = np.s_[: max(0, _HEAD - top)]
    eye[head] = cv2.GaussianBlur(
        cv2.dilate(
            ((keep > 0.6) & (y < 330)).astype(np.uint8)[head],
            np.ones((15, 15), np.uint8),
        ).astype(np.float32),
        (0, 0),
        2,
    )
    dark = np.clip((75 - lum) / 30, 0, 1)
    iris = ((np.maximum(keep, dark) > 0.5) & (y < 330)).astype(np.uint8)[head]
    for mode, size in ((cv2.MORPH_CLOSE, 19), (cv2.MORPH_OPEN, 15)):
        iris = cv2.morphologyEx(iris, mode, ellipse(size)).astype(np.uint8)
    # 瞳の光を白いまま残す
    pupil[head] = cv2.GaussianBlur(iris.astype(np.float32), (0, 0), 0.8)
    dark = np.maximum(dark, pupil)
    bright = np.clip((lum - 150) / 40, 0, 1) * 0.95
    kept = np.maximum(np.maximum(keep, dark), eye * bright)
    alpha = a * np.clip((752 - y) / 12, 0, 1)
    return Skin(
        lum,
        kept,
        rgb,
        alpha.clip(0, 255).astype(np.uint8),
        np.arange(left, right, dtype=np.float32) / SPRITE,
        y[:, 0],
        (left, top, width, height),
    )


def blend_cels(n: float) -> Cels:
    """ほぼ静止した区間だけ前後のコマを混ぜる。ほかは二重に見えるので混ぜない。"""
    a = int(n)
    if (57 <= n < 69 or 321 <= n < 331) and n - a > 0.02:
        return [(a, 1 - n + a), (a + 1, n - a)]
    return [(round(n), 1.0)]


def ping(a: int, b: int, v: float) -> float:
    """a と b の間を往復する。v は進めたコマ数。"""
    n = b - a
    p = v % (2 * n)
    return a + (p if p <= n else 2 * n - p)


def _calm(t: float, happy: bool) -> float:
    """平常時。ゆっくり見回し、まばたきは4秒に1回ほど。"""
    v = t % 4.1
    if v < 0.36:
        return 48 + v * 24
    if happy:
        return ping(57, 69, (v - 0.36) * 6.4)
    return ping(57, 66, (v - 0.36) * 4.8)


def _reach(u: float) -> tuple[float, float]:
    """(舌の伸び 0〜1, 先の巻き付き 0〜1)。u=0 で着弾。"""
    if u < 0:
        return ease((u + 0.08) / 0.08), 0.0
    return 1 - ease((u - 0.13) / 0.23), ease(u / 0.09)


def lick(
    im: Image,
    u: float,
    at: tuple[float, float],
    tip: Floats,
    col: Color,
    k: float,
) -> None:
    """im（体を描いたBGRA）に舌とインク玉を重ねる。"""
    h, w = im.shape[:2]
    root, lip = (np.array(at) + p * SIZE * k for p in (_ROOT, _LIP))
    r = _BALL * k
    if -AIM <= u < 0:
        b = ball(max(2, r * back((u + AIM) / 0.18)), col)
        bob = 3 * math.sin(u * 20) * k
        over(im, b, tip[0] - b.shape[1] / 2, tip[1] + bob - b.shape[0] / 2)
    if not -0.08 <= u < 0.36:
        return
    ext, wrap = _reach(u)
    # 口に入るところで少し小さくなり、最後は玉ごと口の中へ引き込む
    fit = 0.72 + 0.28 * ease(ext / 0.3) if u > 0 else 1
    into = ease(1 - ext / 0.22) if u > 0.1 else 0.0
    lift = np.array([0, 9 * k * into])
    root = root[0] + (root - root[0]) * (1 - 0.75 * into) - lift
    r *= fit
    end = root[-1] + (tip - root[-1]) * ext  # 玉の中心
    d = tip - (np.array(at) + _ROOT[-1] * SIZE * k)
    d = d / max(1, np.hypot(*d))
    n = np.array([-d[1], d[0]])  # 画面の下向き
    rt = 7.5 * k * fit
    s = np.linspace(0, 1, 30)[:, None]
    swell = math.sin(min(1, max(0, u - 0.1) / 0.13) * math.pi)
    bend = (2 + 6 * wrap * swell) * k * ext
    # 当たる前は玉の手前、当たると玉の下へ回り込む
    stop = end - d * (r + 13 * k) * (1 - wrap) + n * (r + rt * 0.7) * wrap
    line = root[-1] + (stop - root[-1]) * s + n * bend * np.sin(s * math.pi)
    pts = np.vstack([root, line[1:]])
    if wrap > 0.02:  # しっぽと同じ渦巻きで玉を包む
        th = np.linspace(0, wrap * math.radians(262), 40)[1:, None]
        curl = n * np.cos(th) + d * np.sin(th)
        pts = np.vstack([pts, end + (r + rt * 0.7) * curl])
    pts = smooth(pts)
    q = np.r_[0, np.cumsum(np.hypot(*np.diff(pts, axis=0).T))]
    base = np.interp(
        q, [0, 40 * k, 60 * k, 130 * k], [13 * k, 15 * k, 14.5 * k, 10.5 * k]
    )
    left = q[-1] - q
    knob = 5 * k * np.exp(-(((left - 13 * k) / (15 * k)) ** 2)) * (1 - wrap)
    thin = rt + (base - rt) * np.clip((left - 60 * k) / (90 * k), 0, 1)
    rad = base * (1 - wrap) + thin * wrap + knob
    if u >= 0:
        b = ball(r, col)
        over(im, b, end[0] - b.shape[1] / 2, end[1] - b.shape[0] / 2)
    lay = tube(h, w, pts, rad, 26 * k)
    a = lay[..., 3].astype(np.float32) / 255
    x = np.arange(w, dtype=np.float32)
    top = np.interp(x, lip[:, 0], lip[:, 1], right=-99)
    rows = np.arange(h, dtype=np.float32)[:, None]
    a *= np.clip(rows - top[None] + 0.5, 0, 1)
    # 根元は原画の舌に溶け込ませる
    fade = 1 - np.clip((x - root[0][0] + 2 * k) / (30 * k), 0, 1)
    a *= 1 - (1 - into) * fade[None]
    below = im[..., 3].astype(np.float32) / 255
    o = a + below * (1 - a)
    color = lay[..., :3] * triple(a)
    under = im[..., :3] * triple(below)
    under *= triple(1 - a)
    color += under
    color /= triple(np.maximum(o, 1e-3))
    im[..., :3] = color.clip(0, 255).astype(np.uint8)
    im[..., 3] = (o * 255).astype(np.uint8)


def bulge(s: Image, u: float) -> Image:
    """頬張った玉が、口から反対の頬、のどへ移る。"""
    if not 0.40 <= u < 1.0:
        return s
    at = [0.40, 0.52, 0.74, 0.86, 1.0]
    cx = np.interp(u, at, [530, 530, 300, 430, 430])
    cy = np.interp(u, at, [380, 380, 375, 470, 540])
    g = 0.42 * ease((u - 0.40) / 0.06) * ease((1.0 - u) / 0.12)
    h, w = s.shape[:2]
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    dx, dy = x - cx * SPRITE, y - (cy + 70) * SPRITE
    f = 1 - g * np.exp(-(dx**2 + dy**2) / (2 * (44 * SPRITE) ** 2))
    return cv2.remap(
        s,
        (cx * SPRITE + dx * f).astype(np.float32),
        ((cy + 70) * SPRITE + dy * f).astype(np.float32),
        cv2.INTER_LINEAR,
    ).astype(np.uint8)


def hidden(match: MatchReading, t: float) -> float:
    """デス・マップ中に画面の左へ引っ込む度合い。1で完全に隠れる。"""
    v = 0.0
    for a, b in match.hide:
        v = max(v, leaving(t, a) * returning(t, b))
    return v


def leaving(t: float, start: float) -> float:
    return ease((t - start + 0.18) / 0.18)


def returning(t: float, end: float) -> float:
    return ease((end + 0.22 - t) / 0.22)


class Character:
    """1試合分のソマル。"""

    def __init__(
        self,
        assets: DecorationAssets,
        match: MatchReading,
        mouths: Sequence[Mouth],
        plan: ClimaxPlan,
        ink: InkArt,
    ) -> None:
        self.assets = assets
        self.match = match
        self.mouths = mouths
        self.plan = plan
        self.ink = ink
        self._skins: dict[tuple[tuple[int, float], ...], Skin] = {}
        # いつもの動きの代わりに取らせる姿勢
        self.forced_pose: tuple[float, float, float] | None = None
        # スペシャルの間の姿勢。None を返したら、いつもの動きにする
        self.special_pose: (
            Callable[[float], tuple[float, float, float] | None] | None
        ) = None

    def body(
        self,
        cels: Cels,
        fill: float,
        t: float,
        them: Color | None = None,
    ) -> Image:
        """fill の高さまで自チーム色、残りは相手色のソマル（BGRA）。"""
        us = self.match.us
        return self._skin(cels).paint(fill, t, us, them or self.match.them)

    def _skin(self, cels: Cels) -> Skin:
        # 同じ姿勢へ戻ったときに使い回す
        key = tuple((i, float(np.float32(w))) for i, w in cels)
        if key not in self._skins:
            if len(self._skins) >= _SKINS:
                self._skins.pop(next(iter(self._skins)))
            self._skins[key] = _prepare_skin(self.assets.character, cels)
        return self._skins[key]

    def fill(self, t: float) -> float:
        """体が自チーム色に染まる割合。"""
        m = self.match
        if not m.has_count:  # 塗りの割合は画面に出ないので、3段階だけ
            return (
                sum(
                    (0.12, 0.5, 1.0)[m.sign(t - i * 0.06) + 1]
                    for i in range(8)
                )
                / 8
            )
        v = 0.0
        for dt in (0, 0.12, 0.24, 0.36):  # 1カウントごとの段差をならす
            n, side = m.need(t - dt), m.sign(t - dt)
            if side > 0:
                v += 1.0 / 4
            elif side == 0:
                v += 0.5 / 4
            elif n is None:
                v += 0.3 / 4
            else:
                far = max(24, m.farthest_need(t) + 1)
                v += 0.92 * clamp(1 - n / far) / 4
        return v

    def pose(self, t: float) -> tuple[float, float, float]:
        """(原画のコマ, 倍率の上乗せ, つぶれ)。話す間だけ口の動きを重ねる。"""
        if self.forced_pose is not None:
            return self.forced_pose
        cheer = self.special_pose(t) if self.special_pose else None
        n, k, sq = cheer or self._act(t)
        # 舌を出して飲み込むまでは、食べる動きが優先
        if any(-0.5 < t - h < 1.0 for h in self.match.strikes):
            return n, k, sq
        for start, shapes in self.mouths:
            i = int((t - start) * 15)
            if t >= start and i < len(shapes):
                shape = shapes[i]
                if 48 <= n <= 69 or 148 <= n <= 153:
                    cel = (66, 69, 148)[shape]
                    return cel, k, 0.036 if shape == 2 else 0
                if 321 <= n <= 331:
                    cel = (331, 326, 148)[shape]
                    return cel, k, 0.036 if shape == 2 else sq
        return n, k, sq

    def _act(self, t: float) -> tuple[float, float, float]:
        m = self.match
        swings = [
            e
            for e in self.plan.moments
            if 0 <= t - e.t < (4.2 if e.kind in _SAD else 3.1)
        ]
        hits = []
        for i, h in enumerate(m.strikes):
            before = (h - m.strikes[i - 1]) * 0.45 if i else 9
            if -min(AIM, before) <= t - h < 1.9:
                hits.append(t - h)
        if swings and not (hits and t - swings[-1].t > 1.45):
            event = swings[-1]
            u = t - event.t
            big = ease(u / 0.13) * ease((1.4 - u) / 0.3)
            big *= self.plan.power(event)
            if event.kind in _SAD:
                n = 237 + u * 24 if u < 2.2 else min(345, 315 + (u - 2.2) * 15)
                return n, 0.12 * big, 0.10 * spring(u, 4, 5)
            return 154 + u * 24, 0.36 * big + 0.05 * spring(u - 0.1, 4, 5), 0
        if hits:
            return self._eat(hits[-1])
        for g in m.gates:
            u = t - g
            if 0 <= u < 1.2:
                k = 0.09 * ease(u / 0.12) * ease((1.2 - u) / 0.3)
                return ping(148, 153, u * 24), k, 0
        return self._wait(t), 0, 0

    @staticmethod
    def _eat(u: float) -> tuple[float, float, float]:
        b = 0.05 * ease((u + 0.05) / 0.08) * ease((0.7 - u) / 0.3)
        if u < -0.08:
            n = 60 + 9 * ease((u + AIM) / 0.25) if u < -0.12 else 70
            return n, 0, 0.07 * ease((u + AIM) / 0.2)
        if u < 0.29:
            return TONGUE_OUT, b, 0
        if u < 0.40:  # 頭が少し高いコマなので、つぶして口の位置を合わせる
            return 148, b, 0.036
        if u < 1.0:
            return (
                69,
                b,
                0.05 * math.sin((u - 0.42) * 26) * ease((1.0 - u) / 0.3),
            )
        return 149, 0, 0.035 * math.exp(-(u - 1.0) * 9)

    def _wait(self, t: float) -> float:
        m = self.match
        need = m.need(t) if m.has_count else None
        if not m.has_count:
            d: int | None = m.sign(t)
        elif need is not None and m.sign(t) <= 0:
            d = 1 - need
        else:
            d = m.diff(t)
        d = -30 if d is None else d
        if (m.overtime and t >= m.overtime[0]) or t > m.regular_end - 10:
            return ping(321, 331, t * 9)
        # 逆転直前はそわそわ見回す
        if m.has_count and -5 <= d <= 0 and m.worst_deficit(t) > 5:
            return ping(57, 69, t * 9)
        return _calm(t, d > 0)

    def _tongue_tip(self, hit: float) -> tuple[float, float]:
        """舌の着弾点。相手のカウント札に触れない手前で止める。"""
        m = self.match
        left = min(
            (b.value for b in m.badge if b.t <= hit + 1.5), default=1920
        )
        # アサリは左上の所持数の札を避けて少し下げる
        return min(_TIP[0], left - 62), _TIP[1] + 6 * (m.rule == "asari")

    def draw(self, im: Image, t: float, slide: float) -> None:
        """常駐のソマルを左上に描く。slide は左へ引っ込む度合い。"""
        m = self.match
        if not m.play[0] + 0.6 <= t <= m.play[1] + 0.05 or slide >= 1:
            return
        n, k, sq = self.pose(t)
        k += 1
        f = self.fill(t)
        for e in m.swings:  # 逆転の瞬間は一気に染まりきる
            if e.kind in ("lead", "ahead") and 0 <= t - e.t < 2:
                f = max(f, 0.6 + 0.4 * ease((t - e.t) / 0.14))
        u = next(
            (t - h for h in reversed(m.strikes) if -AIM <= t - h < 1.0), 9.0
        )
        sprite = bulge(self.body(blend_cels(n), f, t), u)
        big = self.surge(t, k)
        ox, oy = -32 - 12 * big - 460 * slide, -22 - 33 * k + 172 * big
        lash = (
            slide == 0
            and u < 0.36
            and (u < -0.08 or round(n) in (TONGUE_OUT, 148))
        )
        unit = np.zeros(
            (round(480 * k), round((740 if lash else 430) * k), 4), np.uint8
        )
        height = round(sprite.shape[0] * SIZE / SPRITE * k)
        s = cv2.resize(
            sprite,
            (
                round(sprite.shape[1] * SIZE / SPRITE * k),
                round(height * (1 - sq)),
            ),
            interpolation=cv2.INTER_AREA,
        )
        # つぶれても足元は動かさない
        y0 = round(6 * k) + height - s.shape[0]
        s, y0 = s[max(0, -y0) :], max(0, y0)
        x0 = round(34 * k)
        unit[y0 : y0 + s.shape[0], x0 : x0 + s.shape[1]] = s
        if lash:
            tx, ty = self._tongue_tip(t - u)
            lick(
                unit,
                u,
                (34 * k, (6 + 70 * SIZE) * k),
                np.array([tx - ox - _PAD, ty - oy - _PAD], float),
                m.us,
                k,
            )
        for e in self.plan.moments:
            if e.kind not in ("lead", "ahead", "wipe", "win"):
                continue
            if not 0 <= t - e.t < _SPLASH:
                continue
            size = self.plan.power(e)
            if size > 0.5:  # 中央の通知の手前で止める
                k_splash = 0.68 * size * 0.92
                self.ink.splash(
                    im, t - e.t, (250, 440), k_splash, m.us, _SPLASH, 545
                )
        st = sticker(unit, 0, 6, 12)
        if lash:  # 通知と進行線に、舌先の落ち影も掛けない
            y, x = np.mgrid[0 : st.shape[0], 0 : st.shape[1]]
            y, x = y + round(oy), x + round(ox)
            cut = np.clip(np.minimum(269 - y, y - 180) / 8, 0, 1)
            shadow = (x >= 490) & (st[..., 3] < 125)
            st[..., 3] = np.where(shadow, st[..., 3] * cut, st[..., 3]).astype(
                np.uint8
            )
        over(im, st, ox, oy)

    def surge(self, t: float, k: float) -> float:
        """逆転の瞬間に大きくなって下がる度合い。"""
        if any(0 <= t - e.t < 1.9 for e in self.plan.moments):
            return clamp((k - 1.1) / 0.26)
        return 0
