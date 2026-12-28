"""デス中の演出。ソマルがその場で止まり木に崩れ、復活に向けて起き上がる。"""

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image as PILImage
from PIL import ImageDraw

from splat_replay.domain.models.match_reading import clamp
from splat_replay.domain.services.match_dream import Dream

from .character import (
    SIZE,
    SPRITE,
    Character,
    Skin,
    blend_cels,
    leaving,
    returning,
)
from .compositing import (
    Color,
    Floats,
    Image,
    back,
    ease,
    over,
    sticker,
    triple,
)
from .sprite_key import cut_out

_HEAD_ROOM = 40  # 描画用の下地を画面より上へ広げる高さ
_PERCH = 478  # 原画で止まり木の上端の行
_HIT, _SLUMP = 0.18, 0.55  # ビクッとする時間と、倒れ切るまでの時間（秒）
_WAKE = 0.6  # 起き上がり始める進み具合
_ART_SCALE = 0.74  # 生成した絵 → 常駐の原画の座標への拡大率
# 原画の座標より左へ広げる幅と、下地の (幅, 高さ)
_ART_LEFT, _ART_SIZE = 80, (640, 760)
_Ellipse = tuple[int, int, int, int, int]
# 絵の中の棒の囲み, 合わせる中心x, 白目の楕円 (x, y, 半径x, 半径y, 傾き°)
_ART: dict[
    str, tuple[tuple[int, int, int, int], int, tuple[_Ellipse, _Ellipse]]
] = {
    "fall": (
        (612, 556, 1020, 610),
        760,
        ((547, 187, 48, 42, 0), (442, 347, 45, 55, 0)),
    ),
    "ko_a": (
        (655, 385, 1030, 442),
        750,
        ((567, 346, 59, 58, 0), (445, 488, 45, 40, 0)),
    ),
    "rise": (
        (474, 446, 1028, 502),
        750,
        ((483, 307, 52, 27, -22), (665, 243, 40, 22, -20)),
    ),
    "stand": (
        (474, 469, 1028, 524),
        750,
        ((525, 232, 55, 30, -22), (702, 176, 38, 21, -18)),
    ),
}
# 尾が棒の後ろを通る絵は、棒を消すと尾が切れるので上下の色で埋める:
# (上の行, 左, 右, 下の行, 左, 右)
_BEHIND = {"stand": (466, 946, 987, 529, 952, 1012)}
_ROD = (247, 496)  # 常駐の原画で、止まり木の中心
_CROWN = (505, 160)  # 伸びた絵で、星が回る頭の上（絵の座標）
_BAR = (62, 446, 250, 42)  # 「もどるまで」の (左, 上, 幅, 高さ)
_PERCH_FRAME = 216  # 足が棒から離れていて、止まり木だけを切り出せる原画


def _stack(d: Image, s: Image, x: float, y: float) -> None:
    """透明度を保ったまま BGRA を重ねる。"""
    x, y = round(x), round(y)
    h, w = s.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(d.shape[1], x + w), min(d.shape[0], y + h)
    if x0 >= x1 or y0 >= y1:
        return
    top, under = s[y0 - y : y1 - y, x0 - x : x1 - x], d[y0:y1, x0:x1]
    # どちらも透けている所は変わらない
    left, up, wide, high = cv2.boundingRect(
        cv2.max(top[..., 3], under[..., 3])
    )
    if not wide:
        return
    area = np.s_[up : up + high, left : left + wide]
    a, b = top[area].astype(np.float32), under[area].astype(np.float32)
    al = a[..., 3] / 255
    below = b[..., 3] / 255 * (1 - al)
    o = al + below
    rgb = cv2.cvtColor(a, cv2.COLOR_BGRA2BGR) * triple(al)
    rgb += cv2.cvtColor(b, cv2.COLOR_BGRA2BGR) * triple(below)
    rgb /= triple(np.maximum(o, 1e-3))
    mixed = cv2.merge((*cv2.split(rgb), o * 255))
    under[area] = mixed.clip(0, 255).astype(np.uint8)


@lru_cache(1)
def _rod_mask(h: int, w: int) -> Image:
    """原画のうち、止まり木の所だけ 255。"""
    y, x = np.mgrid[0:h, 0:w]
    rod = (y > _PERCH - (x - 115) * 0.035) & (x > 100)
    return (rod & (x < 380) & (y < 530)).astype(np.uint8) * np.uint8(255)


def _seat(k: float) -> tuple[Floats, float]:
    """倍率 k のとき、原画の (0, 0) が来る位置と、原画の拡大率。"""
    at = np.array([-2 + 34 * k, 8 - 27 * k + _HEAD_ROOM])
    return at, SIZE / SPRITE * k


def _spot(name: str, x: float, y: float) -> tuple[float, float]:
    """生成した絵の点が来る、常駐の原画の座標。"""
    (_, y0, _, y1), cx, _ = _ART[name]
    return (
        _ROD[0] + (x - cx) * _ART_SCALE,
        _ROD[1] + (y - (y0 + y1) / 2) * _ART_SCALE,
    )


def _stars(s: Image, x: float, y: float, t: float, count: int) -> None:
    """頭の上を回る星。回復するほど数が減る。"""
    for i in range(count):
        q = t * 4.5 + i * 2 * np.pi / count
        c = np.array([x + 62 * np.cos(q), y + 15 * np.sin(q)])
        a = np.arange(10) * np.pi / 5 - np.pi / 2 + q
        r = np.where(np.arange(10) % 2, 8, 17) * 1.0
        pts = (c + np.c_[r * np.cos(a), r * np.sin(a)]).astype(np.int32)
        cv2.polylines(s, [pts], True, (20, 18, 18, 255), 6, cv2.LINE_AA)
        cv2.fillPoly(s, [pts], (90, 235, 255, 255), cv2.LINE_AA)


def _join_tail(rgb: Image, alpha: Image, keep: Image, name: str) -> None:
    top, l0, r0, bottom, l1, r1 = _BEHIND[name]
    cols = np.arange(rgb.shape[1])
    for row in range(top, bottom + 1):
        f = (row - top) / (bottom - top)
        left, right = round(l0 + (l1 - l0) * f), round(r0 + (r1 - r0) * f)
        u = np.linspace(0, 1, right - left + 1)
        for c in range(3):
            a = np.interp(l0 + u * (r0 - l0), cols, rgb[top, :, c])
            b = np.interp(l1 + u * (r1 - l1), cols, rgb[bottom, :, c])
            rgb[row, left : right + 1, c] = a + (b - a) * f
        alpha[row, left : right + 1] = 255
        keep[row, left : right + 1] = 0


class KnockoutScene:
    """1試合分のデス演出。"""

    def __init__(
        self, character: Character, dreams: Sequence[Dream] = ()
    ) -> None:
        self._pops = {d.fall: d.pop for d in dreams}
        self.character = character
        self.assets = character.assets
        self.match = character.match
        self._skins: dict[str, Skin] = {}

    def slide(self, t: float) -> float:
        """常駐ソマルが消える度合い。

        やられてから戻るまでは消してこの演出に譲り、横への出入りはしない。
        """
        v = 0.0
        dead = self.match.own_knockouts
        for a, b in self.match.hide:
            inside = sorted((x, y) for x, y in dead if a - 1 <= x <= b)
            if not inside:
                v = max(v, leaving(t, a) * returning(t, b))
                continue
            x, y = inside[0][0], inside[-1][1]
            if any(p <= t < q for p, q in inside):
                v = 1.0
            elif t < x:  # やられる前からマップを開いていた分
                v = max(v, leaving(t, a) * ease((x - t) / 0.18))
            elif t >= y and b - y > 0.01:  # 復活後もマップを開いている分
                v = max(v, ease((t - y) / 0.18) * returning(t, b))
        return v

    def draw(self, im: Image, t: float, us: Color) -> None:
        for a, b in self.match.own_knockouts:
            if not a <= t < b:
                continue
            if t - a > _HIT:  # 垂れた手が手前に掛かるよう、先に描く
                pop = back(clamp((t - a - _HIT) / 0.25))
                x, y, w, _ = _BAR
                st = sticker(self._bar((t - a) / (b - a), us), 0, 6, 8)
                pad = (st.shape[1] - w) // 2
                over(im, st, x - pad - (x + w) * (1 - pop), y - pad)
            figure = sticker(self._figure(t, a, b), 0, 6, 12)
            over(im, figure, -30, -30 - _HEAD_ROOM)

    def _bar(self, progress: float, us: Color) -> Image:
        _, _, w, h = _BAR
        p = clamp(progress)
        im = PILImage.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle(
            (0, 0, w - 1, h - 1), h // 2, fill=(18, 18, 22, 255)
        )
        inner = h // 2 - 4
        d.rounded_rectangle(
            (4, 4, w - 5, h - 5), inner, fill=(70, 70, 78, 255)
        )
        if p > 0.02:
            right = 4 + max(h - 8, (w - 9) * p)
            d.rounded_rectangle(
                (4, 4, right, h - 5), inner, fill=(*us[::-1], 255)
            )
        d.text(
            (w / 2, h / 2),
            "もどるまで",
            font=self.assets.font(h - 14),
            fill="white",
            anchor="mm",
            stroke_width=4,
            stroke_fill=(18, 18, 22),
        )
        return np.asarray(im)[..., [2, 1, 0, 3]].copy()

    def _figure(self, t: float, a: float, b: float) -> Image:
        """ビクッ → 崩れる → 伸びる → 起きかけて伸びる → 起きて座り直す。"""
        u = np.zeros((580, 500, 4), np.uint8)
        e = t - a
        if e < _HIT:
            _, k, _ = self.character.pose(a)
            shake = float(10 * np.sin(e * 90) * (1 - e / _HIT))
            self._sit(u, t, 256, k + 1, shake)
            return u
        if e < _SLUMP:
            v = (e - _HIT) / (_SLUMP - _HIT)
            self._pose_art(u, t, "fall", 0.0, -12 + 24 * v * v)
            return u
        p = self._progress(t, a, b)
        if p < 0.45 or 0.52 <= p < _WAKE:
            self._stretch(u, t, e, p)
        elif p < 0.67:  # 頭を上げかける
            self._pose_art(u, t, "rise", 0.0, float(3 * np.sin(e * 9)))
        elif p < 0.74:  # 棒を押して立ち上がりかける
            self._pose_art(u, t, "stand", float(3 * np.sin(e * 11)), 0.0)
        elif p < 0.85:  # 半目で座り直して、頭を振る
            v = (p - 0.74) / 0.11
            shake = float(9 * (1 - v) * np.sin(v * 25))
            self._sit(u, t, 232, 1.0, shake)
        elif p < 0.93:
            self._sit(u, t, 318, 1.0)
        else:
            n, k, _ = self.character.pose(b)
            self._sit(u, t, n, 1 + k * ease((p - 0.93) / 0.07))
        return u

    def _progress(self, t: float, a: float, b: float) -> float:
        """起き上がりの進み。夢を見ている間は寝かせ、割れたら起こす。"""
        start = a + _SLUMP
        pop = self._pops.get(a)
        if pop is None:
            return clamp((t - start) / max(0.1, b - start))
        if t < pop:
            return _WAKE * clamp((t - start) / (pop - start))
        return _WAKE + (1 - _WAKE) * clamp((t - pop) / (b - pop))

    def _stretch(self, u: Image, t: float, e: float, p: float) -> None:
        """グデっと伸びる。"""
        land = float(12 * np.sin(np.pi * clamp((e - _SLUMP) / 0.22)))
        if p >= 0.45:
            self._pose_art(u, t, "ko_a", 0.0, land)
            return
        twitch = 4 * np.sin(e * 40) * max(0.0, 1 - (e % 1.2) / 0.2)
        self._pose_art(u, t, "ko_a", float(twitch), land)
        at, g = _seat(1.0)
        hx, hy = at + g * np.array(_spot("ko_a", *_CROWN))
        count = 3 if p < 0.15 else 2 if p < 0.3 else 1
        _stars(u, max(84.0, float(hx)), float(hy), t, count)

    def _raw(self, t: float, n: float) -> Image:
        fill = self.character.fill(t)
        return self.character.body(blend_cels(n), fill, t)

    def _sit(
        self, u: Image, t: float, n: float, k: float, dx: float = 0.0
    ) -> None:
        """止まり木に座っている姿（原画のまま）。"""
        at, g = _seat(k)
        f = cv2.resize(
            self._raw(t, n), None, fx=g, fy=g, interpolation=cv2.INTER_AREA
        ).astype(np.uint8)
        _stack(u, f, at[0] + dx, at[1])

    def _perch(self, u: Image, t: float) -> None:
        """止まり木だけ（常駐と同じ場所に置いたまま）。"""
        f = self._raw(t, _PERCH_FRAME)
        f[..., 3] = cv2.bitwise_and(f[..., 3], _rod_mask(*f.shape[:2]))
        at, g = _seat(1.0)
        s = cv2.resize(f, None, fx=g, fy=g, interpolation=cv2.INTER_AREA)
        _stack(u, s.astype(np.uint8), at[0], at[1])

    def _pose_art(
        self, u: Image, t: float, name: str, dx: float, dy: float
    ) -> None:
        self._perch(u, t)
        at, g = _seat(1.0)
        f = cv2.resize(
            self._paint(t, name),
            None,
            fx=g,
            fy=g,
            interpolation=cv2.INTER_AREA,
        ).astype(np.uint8)
        _stack(u, f, at[0] - _ART_LEFT * g + dx, at[1] + dy)

    def _paint(self, t: float, name: str) -> Image:
        """常駐と同じ配色で塗る。"""
        if name not in self._skins:
            self._skins[name] = self._skin(name)
        m = self.match
        return self._skins[name].paint(self.character.fill(t), t, m.us, m.them)

    def _skin(self, name: str) -> Skin:
        """境目の高さは、体の上下に対する割合で決める。"""
        rgb, alpha, keep, white = (
            x.astype(np.float32) for x in self._prepare(name)
        )
        lum = rgb.mean(2)
        rows = np.flatnonzero((alpha > 128).any(1))
        y = np.arange(lum.shape[0], dtype=np.float32)
        x = np.arange(lum.shape[1], dtype=np.float32)
        dark = np.clip((75 - lum) / 30, 0, 1)
        eyes = white / 255 * np.clip((lum - 120) / 40, 0, 1)
        return Skin(
            lum,
            np.maximum(np.maximum(keep / 255, dark), eyes),
            rgb,
            alpha.astype(np.uint8),
            (x - _ART_LEFT) / SPRITE,
            75 + (y - rows[0]) / (rows[-1] - rows[0]) * 675,
        )

    def _prepare(self, name: str) -> tuple[Image, Image, Image, Image]:
        """絵を切り抜いて原画の座標へ置く。描かれた棒は消す。"""
        (x0, y0, x1, y1), _, eyes = _ART[name]
        rgb, alpha, keep = cut_out(self.assets.image(f"knockout_{name}"))
        hi, lo = rgb.max(2).astype(int), rgb.min(2).astype(int)
        rod = np.zeros_like(alpha)
        black = (hi < 115) & (hi - lo < 30)
        rod[y0:y1, x0:x1] = black[y0:y1, x0:x1] * 255
        kernel = np.ones((5, 5), np.uint8)
        rod = cv2.morphologyEx(rod, cv2.MORPH_OPEN, kernel)
        alpha = np.where(cv2.dilate(rod, kernel) > 0, 0, alpha).astype(
            np.uint8
        )
        if name in _BEHIND:
            _join_tail(rgb, alpha, keep, name)
        white = np.zeros_like(alpha)
        for x, y, rx, ry, deg in eyes:
            cv2.ellipse(
                white, (x, y), (rx, ry), deg, 0, 360, (255,), -1, cv2.LINE_AA
            )
        ox, oy = _spot(name, 0, 0)
        m = np.array(
            [[_ART_SCALE, 0, ox + _ART_LEFT], [0, _ART_SCALE, oy]], np.float32
        )

        def place(layer: Image) -> Image:
            return cv2.warpAffine(
                layer, m, _ART_SIZE, flags=cv2.INTER_LINEAR
            ).astype(np.uint8)

        return place(rgb), place(alpha), place(keep), place(white)
