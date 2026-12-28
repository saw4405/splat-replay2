"""射出の前に見せる、同じステージとルールでの勝率。インクのタンクで表す。"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

import cv2
import numpy as np
from PIL import Image as PILImage
from PIL import ImageDraw

from splat_replay.domain.models.match_story import Standing

from ..assets import DecorationAssets
from .compositing import (
    Color,
    Floats,
    Image,
    back,
    blur,
    ease,
    ellipse,
    fit,
    over,
    scale,
)
from .sprite_key import cut_out

RUN, HIT = 0.28, 0.62  # インクが走り出す時刻と、ぶつかる時刻（出てからの秒）
_WIDE = 716
_LEFT, _TOP = 1190, 866  # タンクの左上。マップの右下の空き
_UNIT = _WIDE / 700
# タンクの絵（幅1536）で、中の液が見える左右の端
_GLASS = (205 * 0.96, 1391 * 0.96)
_BLACK: Color = (24, 17, 15)
_WHITE: Color = (255, 255, 255)


@dataclass(frozen=True)
class StandingPlan:
    standing: Standing
    start: float
    end: float


@dataclass(frozen=True)
class _Tank:
    """決まった大きさのタンク。liquid は、中の液の範囲。"""

    rgb: Floats
    alpha: Image
    liquid: Floats
    left: float
    right: float
    x: Floats
    y: Floats


def _load_tank(assets: DecorationAssets) -> _Tank:
    rgb, alpha, _ = cut_out(assets.image("tank"))
    x0, y0, w, h = cv2.boundingRect((alpha > 60).astype(np.uint8))
    k = _WIDE / w
    size = _WIDE, round(h * k)
    area = np.s_[y0 : y0 + h, x0 : x0 + w]
    small = cv2.resize(rgb[area], size, interpolation=cv2.INTER_AREA)
    left, right = ((v - x0) * k for v in _GLASS)
    tall = size[1]
    mask = PILImage.new("L", (size[0] * 4, tall * 4), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (left * 4, 0.078 * tall * 4, right * 4, 0.925 * tall * 4),
        0.10 * tall * 4,
        fill=255,
    )
    liquid = cv2.resize(np.asarray(mask), size, interpolation=cv2.INTER_AREA)
    y, x = np.mgrid[0:tall, 0:_WIDE].astype(np.float32)
    return _Tank(
        small.astype(np.float32),
        cv2.resize(alpha[area], size, interpolation=cv2.INTER_AREA).astype(
            np.uint8
        ),
        liquid.astype(np.float32) / 255,
        left,
        right,
        x,
        y,
    )


def _step(d: Floats) -> Floats:
    """0 を境に 0 から 1 へ替わる、なめらかな境目。"""
    return np.clip(d / 1.6 + 0.5, 0, 1)[..., None]


class StandingPainter:
    def __init__(
        self,
        plan: StandingPlan,
        assets: DecorationAssets,
        us: Color,
        them: Color,
    ) -> None:
        self.plan = plan
        self._assets = assets
        self._us, self._them = us, them
        self._letters: dict[tuple[str, int, Color], Image] = {}
        self._tank: _Tank | None = None

    def paint(self, im: Image, t: float) -> None:
        plan = self.plan
        if not plan.start <= t < plan.end:
            return
        u, out = t - plan.start, ease(1 - (plan.end - t) / 0.2)
        dx = 780 * (1 - min(1.02, back(u / RUN))) + 820 * out
        shown = ease(u / 0.25) * (1 - out)
        if shown > 0.02:
            z = scale(_backing(), 0.6 + 0.4 * shown)
            _center(im, z, 1552, 838, shown)
        s = plan.standing
        percent = s.percent
        title_y = 668 if percent is not None or not s.total else 772
        title = fit(self._text(f"{s.stage}  {s.rule}", 38, self._us), 760)
        middle = _LEFT + _WIDE / 2 + dx
        _drop(im, title, middle - dx * 0.4, title_y, u - 0.1)
        o = u - HIT
        if not s.total:
            z = fit(self._text("初めての組み合わせ！", 76, self._us), 740)
            _drop(im, z, middle, 840, o)
            return
        self._draw_tank(im, u, dx, s.won / s.total)
        if percent is not None and o > 0:
            z = scale(self._headline(percent), 1 + 0.55 * (1 - ease(o / 0.13)))
            _center(im, z, middle, 781, min(1.0, o / 0.08))
        self._score(im, u - 0.38, dx)

    def _draw_tank(self, im: Image, u: float, dx: float, share: float) -> None:
        """両端からインクが走り、ぶつかって揺れる。"""
        o = u - HIT
        if o < 0:
            q = ease((u - RUN) / (HIT - RUN)) ** 1.3
            left, right = share * q, (1 - share) * q
        else:
            sway = 0.11 * np.exp(-3.4 * o) * np.sin(o * 12.5)
            left = min(1.0, max(0.0, share + float(sway)))
            right = 1 - left
        rough = 0.8 + 2.2 * float(np.exp(-2.6 * max(0.0, o)))
        z = self._filled_tank(left, right, u, rough)
        jolt = 9 * np.exp(-12 * o) * np.sin(o * 55) if o > 0 else 0.0
        shadow = np.zeros((z.shape[0] + 48, z.shape[1] + 48, 4), np.uint8)
        shadow[30:-18, 24:-24, 3] = z[..., 3]
        shadow[..., 3] = (blur(shadow[..., 3], 8.4) * 0.6).astype(np.uint8)
        x, y = _LEFT + dx, _TOP + float(jolt)
        over(im, shadow, x - 24, y - 24)
        over(im, z, x, y)
        if 0.05 < o < 0.55:
            self._spray(im, o, share)

    def _filled_tank(
        self, left: float, right: float, t: float, rough: float
    ) -> Image:
        """left, right は両端のインクが届いた割合。間は空のガラス。"""
        if self._tank is None:
            self._tank = _load_tank(self._assets)
        k, x, y = self._tank, self._tank.x, self._tank.y
        tall, span, n = k.rgb.shape[0], k.right - k.left, _UNIT
        full = left + right > 0.995
        lum = k.rgb.mean(2)
        # 絵の中の液のつやを、ゆらして流す
        wx = x + 7 * n * np.sin(y / (17 * n) + t * 1.7)
        wx += 5 * n * np.sin(x / (41 * n) - t * 1.1)
        wy = y + 5 * n * np.sin(x / (29 * n) + t * 1.4)
        wy = np.clip(wy, 0.27 * tall, 0.84 * tall)
        flow = cv2.remap(
            lum,
            wx.astype(np.float32),
            wy.astype(np.float32),
            cv2.INTER_LINEAR,
        )
        inside = (y > 0.27 * tall) & (y < 0.84 * tall)
        lum = np.where(inside, flow, lum)
        v = np.clip((lum - 88) / 85, 0, 1.25)
        v = v * v * (3 - 2 * np.minimum(v, 1))
        shade = (0.62 + 0.62 * v - 0.24 * (y / tall - 0.1))[..., None]

        def wobble(s: float) -> Floats:
            w = 9 * np.sin(y / (15 * n) + t * 6 + s)
            w += 6 * np.sin(y / (7.5 * n) - t * 8.5 + s * 2)
            return rough * n * (w + 10 * np.sin(y / (34 * n) + t * 3.1))

        el = k.left + span * left + wobble(0)
        er = k.right - span * right + wobble(0 if full else 2)
        a, b = _step(el - x), _step(x - er)
        us = np.array(self._us, np.float32)
        them = np.array(self._them, np.float32)
        empty = np.array((58, 50, 48), np.float32) * (0.6 + 0.7 * v[..., None])
        both = np.maximum(a, b)
        color = us * a + them * b * (1 - a)
        color = color / np.maximum(a + b * (1 - a), 1e-3)
        ink = empty * (1 - both) + color * shade * both
        edges = [(el, 1)] if left > 0.01 else []
        edges += [(er, -1)] if right > 0.01 and not full else []
        for edge, way in edges:  # 境目は盛り上がって光る
            d = (x - edge) * way / n
            shine = np.exp(-(((d + 4) / 3.2) ** 2)) * 0.85
            ink += (255 - ink) * shine[..., None]
            ink *= 1 - 0.45 * np.exp(-(((d - 5) / 6) ** 2))[..., None]
        if full and 0.03 < left < 0.97:
            self._mingle(ink, left, t, rough)
        gloss = np.clip((lum - 196) / 50, 0, 1)[..., None] * 0.92
        ink += (255 - ink) * gloss
        g = k.liquid[..., None]
        out = k.rgb * (1 - g) + ink * g
        return np.dstack([out.clip(0, 255), k.alpha]).astype(np.uint8)

    def _mingle(
        self, ink: Floats, left: float, t: float, rough: float
    ) -> None:
        """境目で混ざり合う、両チームの粒。"""
        k = self._tank
        assert k is not None
        tall, n = k.rgb.shape[0], _UNIT
        middle = k.left + (k.right - k.left) * left
        for i in range(6):
            p = (t * (0.42 + 0.05 * i) + i * 0.618) % 1
            way = 1 if i % 2 else -1
            cx = middle + way * (10 + 46 * p) * n
            cy = tall * (0.30 + 0.52 * ((i * 0.381 + 0.12) % 1))
            cy += 5 * n * float(np.sin(t * 2 + i * 2))
            r = (9 - 6 * p) * n * min(1.0, rough + 0.3)
            q = np.clip(r - np.hypot(k.x - cx, k.y - cy), 0, 1)[..., None]
            lit = 1.15 - 0.35 * np.clip((k.y - cy) / r, -1, 1)[..., None]
            color = np.array(self._us if way > 0 else self._them, np.float32)
            ink += (color * 1.05 * lit - ink) * q

    def _spray(self, im: Image, o: float, share: float) -> None:
        """ぶつかったしぶき。"""
        assert self._tank is not None
        k = self._tank
        x = _LEFT + k.left + (k.right - k.left) * share
        for i in range(14):
            a = -np.pi * (i + 0.5) / 14
            far = (210 + 170 * ((i * 0.618) % 1)) * o
            px = int(x + np.cos(a) * far * 1.5)
            py = int(_TOP + 30 + np.sin(a) * far * 1.3 + 900 * o * o)
            r = (13 - 8 * ((i * 0.37) % 1)) * (1 - o / 0.55)
            r = int(r * min(1.0, o / 0.07))
            if r > 1:
                color = self._us if np.cos(a) > 0 else self._them
                cv2.circle(im, (px, py), r + 4, _BLACK, -1, cv2.LINE_AA)
                cv2.circle(im, (px, py), r, color, -1, cv2.LINE_AA)

    def _text(self, text: str, size: int, outer: Color) -> Image:
        key = text, size, outer
        if key not in self._letters:
            self._letters[key] = _solid_letters(
                self._assets, text, size, outer
            )
        return self._letters[key]

    def _headline(self, percent: int) -> Image:
        """「勝率」に、大きい数字を続ける。"""
        label = self._text("勝率", 58, self._us)
        digits = self._text(str(percent), 138, self._us)
        sign = self._text("%", 99, self._us)
        h = digits.shape[0]
        at = label.shape[1] - 34
        after = at + digits.shape[1] - 70
        z = np.zeros((h, after + sign.shape[1], 4), np.uint8)
        over(z, label, 0, h - label.shape[0] - 16)
        over(z, digits, at, 0)
        over(z, sign, after, h - sign.shape[0] - 14)
        return z

    def _score(self, im: Image, v: float, dx: float) -> None:
        """タンクの両端に、勝ちと負けの数。"""
        if v <= 0:
            return
        assert self._tank is not None
        k, s = self._tank, self.plan.standing
        y = _TOP + k.rgb.shape[0] * 0.54
        won = self._text(f"{s.won}勝", 49, self._us)
        lost = self._text(f"{s.lost}敗", 49, self._them)
        left = _LEFT + dx + k.left + won.shape[1] / 2 - 9
        right = _LEFT + dx + k.right - lost.shape[1] / 2 + 9
        _center(im, won, left, y, min(1.0, v / 0.15))
        _center(im, lost, right, y, min(1.0, v / 0.15))


def _center(
    im: Image, s: Image, x: float, y: float, opacity: float = 1.0
) -> None:
    over(im, s, x - s.shape[1] / 2, y - s.shape[0] / 2, opacity)


def _drop(im: Image, s: Image, x: float, y: float, v: float) -> None:
    if v > 0:
        z = scale(s, 1 + 0.4 * (1 - ease(v / 0.14)))
        _center(im, z, x, y, min(1.0, v / 0.1))


@cache
def _backing() -> Image:
    """黒いインクの下地。明るいマップの上でも、文字とタンクを沈ませない。"""
    w, h, rng = 860, 480, np.random.default_rng(6)
    m = np.zeros((h, w), np.uint8)
    middle = w // 2, h // 2 + 6
    cv2.ellipse(m, middle, (352, 158), -3, 0, 360, (255,), -1, cv2.LINE_AA)
    for i in range(30):
        a = i / 30 * 2 * np.pi + rng.uniform(-0.08, 0.08)
        d, r = rng.uniform(0.93, 1.16), int(rng.uniform(9, 40))
        at = (
            int(w / 2 + np.cos(a) * 340 * d),
            int(h / 2 + np.sin(a) * 152 * d),
        )
        cv2.circle(m, at, r, (255,), -1, cv2.LINE_AA)
    soft = np.clip((blur(m, 7) - 110) * 6, 0, 255) * 0.86
    color = np.full((h, w, 3), (26, 18, 17), np.uint8)
    return np.dstack([color, soft]).astype(np.uint8)


def _solid_letters(
    assets: DecorationAssets, text: str, size: int, outer: Color
) -> Image:
    """斜めの白い文字に、黒とチーム色の縁、下方向の厚みを付ける。"""
    q = 2  # 2倍で描いて縮める
    font = assets.font(size * q)
    x0, _, x1, _ = font.getbbox(text)
    pad, lean = 26 * q, 0.14
    w = int(x1 - x0 + 2 * pad + size * q * lean)
    h = size * q + 2 * pad
    canvas = PILImage.new("L", (w, h), 0)
    ImageDraw.Draw(canvas).text(
        (pad - x0, h / 2), text, font=font, fill=255, anchor="lm"
    )
    tilt = np.array([[1, -lean, lean * h * 0.72], [0, 1, 0]], np.float32)
    m = cv2.warpAffine(np.asarray(canvas), tilt, (w, h)).astype(np.uint8)
    thick = max(3, size // 15) * q
    dark = cv2.dilate(m, ellipse(2 * thick + 1))
    wide = thick + max(2, size // 26) * q
    rim = cv2.dilate(m, ellipse(2 * wide + 1)).astype(np.uint8)
    deep = rim.copy()
    for i in range(1, max(2, size // 13) * q):
        deep = np.maximum(deep, np.roll(rim, i, 0))
    edge = np.array(outer, np.float32)
    c = np.empty((h, w, 3), np.float32)
    c[:] = edge * 0.42

    def lay(mask: np.ndarray, color: Floats) -> None:
        a = mask.astype(np.float32)[..., None] / 255
        c[:] = c * (1 - a) + color * a

    lay(rim, edge)
    lay(dark, np.array(_BLACK, np.float32))
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None, None]
    face = np.array(_WHITE, np.float32) * (
        1 - 0.10 * np.clip((y - 0.24) / 0.52, 0, 1)
    )
    face = np.broadcast_to(face, c.shape).copy()
    face[int(h * 0.52) :] *= 0.95
    soft = blur(m, 1.6 * q) / 255
    lit = np.clip((soft - np.roll(soft, 2 * q, 0)) * 1.6, -1, 1)[..., None]
    face = np.where(
        lit > 0, face + (255 - face) * lit, face * (1 + 0.28 * lit)
    )
    lay(m, face)
    shadow = np.roll(blur(deep, 7 * q), 6 * q, 0) * 0.55
    c[deep == 0] = (12, 8, 8)
    out = np.dstack([c, np.maximum(deep, shadow)]).clip(0, 255)
    return cv2.resize(
        out.astype(np.uint8), (w // q, h // q), interpolation=cv2.INTER_AREA
    ).astype(np.uint8)
