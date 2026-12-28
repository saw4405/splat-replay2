"""山場の数秒だけ、左下のグラフをインクであふれさせて大見出しに変える。

ためる（逆転まであと少し）→ はじける → 流れ落ちてグラフへ戻る。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence

import cv2
import numpy as np
from PIL import Image as PILImage
from PIL import ImageDraw

from splat_replay.domain.models.match_reading import MatchReading, clamp
from splat_replay.domain.services.match_climax import Climax, ClimaxPlan

from ..assets import DecorationAssets
from .compositing import Color, Floats, Image, back, ease, over, sticker
from .ink import InkArt, dripping_edge
from .tongue import ball

HEAD = 72  # グラフの見出しの高さ
DARK = (22, 18, 18)
_WIDE = 170  # いちばん大きい山場で右へ広げる幅。撃破通知の手前で止まる
_OPEN, _DRAIN = 0.26, 0.5
_POP = 0.14  # 全員撃破で、相手色の玉が弾けるのを見せてから染める
_BIG = 0.35  # この強さ以上で、面いっぱいにあふれさせる
_LINGER = 0.45  # 延長の決着の直前に、消えるはずのグラフを残す秒数

Graph = Callable[[float, int, int], Image]  # 時刻, 幅, 高さ → 線グラフ
Header = Callable[[float, int], Image]  # 時刻, 幅 → 見出しの帯


def _smooth(x: Floats) -> Floats:
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


class ClimaxPanel:
    """左下のグラフと同じ場所に出す、山場のパネル。"""

    def __init__(
        self,
        assets: DecorationAssets,
        match: MatchReading,
        plan: ClimaxPlan,
        ink: InkArt,
        colors: tuple[Color, Color],
        size: tuple[int, int],
        graph: Graph,
        header: Header,
    ) -> None:
        self.assets = assets
        self.match = match
        self.plan = plan
        self.ink = ink
        self.us, self.them = colors
        self.width, self.height = size
        self._graph = graph
        self._header = header
        self._letters: dict[tuple[str, int], Image] = {}

    def closing_soon(self, t: float) -> bool:
        """延長の決着の演出が、左下を受け持つ時間か。"""
        f = self.plan.finish
        return f is not None and f[0] - _LINGER <= t < f[1]

    def splash_at(self, t: float) -> tuple[float, float, Color] | None:
        """パネルの後ろの飛沫の (経過, 強さ, 色)。"""
        now = self._now(t)
        if now is None or now.power < _BIG:
            return None
        color = self.them if now.kind == "lost" else self.us
        return t - now.t, now.power, color

    def draw(self, t: float) -> Image | None:
        """山場のパネル。何も起きていなければ None（いつものグラフのまま）。"""
        now = self._now(t)
        if now is None:
            chase = self.plan.chase(t)
            if chase <= 0:
                return None
            last = max(s.t for s in self.match.count_us if s.t <= t)
            return self._board(
                t,
                self.width,
                round(HEAD + 66 * chase),
                str(self.match.need(t)),
                math.exp(-8 * (t - last)) * (0.4 + 0.6 * chase),
            )
        if now.power < _BIG:
            return self._small(now, t)
        return self._flood(now, t)

    def plain(self, t: float) -> Image:
        """グラフと見出しの帯。角は丸めない。"""
        s = self._chart(t, self.width)
        over(s, self._header(t, self.width), 0, 0)
        return s

    def parts(self, t: float) -> tuple[Image, Image]:
        """plain の材料。どちらも前と同じ物なら、plain も同じ絵になる。"""
        w = self.width
        return self._graph(t, w, self.height - HEAD), self._header(t, w)

    @staticmethod
    def _stay(now: Climax) -> float:
        """はじけてから流れ落ち始めるまで。決着は、勝敗画面まで出したまま。"""
        return 1e9 if now.kind == "finish" else _OPEN + 0.75 + now.power

    def _now(self, t: float) -> Climax | None:
        """いま効いている山場。後から来たものを優先する。"""
        closing, finish = self.plan.closing, self.plan.finish
        if closing and finish and finish[0] <= t < finish[1]:
            return closing
        return next(
            (
                c
                for c in reversed(self.plan.climaxes)
                if 0 <= t - c.t < self._stay(c) + _DRAIN
            ),
            None,
        )

    def _chart(self, t: float, w: int) -> Image:
        """不透明な下地に、線グラフだけを置いたもの。"""
        s = np.zeros((self.height, w, 4), np.uint8)
        s[HEAD:] = self._graph(t, w, self.height - HEAD)
        color = np.where(s[..., 3:] > 0, s[..., :3], np.array(DARK, np.uint8))
        full = np.full((self.height, w), 255, np.uint8)
        return np.dstack([color, full]).astype(np.uint8)

    def _board(
        self, t: float, w: int, head: int, number: str, pulse: float
    ) -> Image:
        """グラフ。見出しの帯は head まで広がり、下端は垂れたインクになる。"""
        s = self._chart(t, w)
        y = np.arange(self.height)[:, None]
        level = head + dripping_edge(w, t, 9)[None]
        mask = np.clip(level - y + 0.5, 0, 1).astype(np.float32)
        over(s, self.ink.liquid(mask, self.us, t, 18), 0, 0)
        if not number:
            return s
        n = self._lettering(number, int(62 + (head - HEAD) * 0.62))
        a = self._fit("逆転まで", 42, w - n.shape[1] - 46)
        cy = head / 2 + 2
        over(s, a, 16, cy - a.shape[0] / 2)
        k = 1 + 0.28 * pulse
        z = cv2.resize(
            n, None, fx=k, fy=k, interpolation=cv2.INTER_LINEAR
        ).astype(np.uint8)
        x = 26 + a.shape[1] + (n.shape[1] - z.shape[1]) / 2
        over(s, z, x, cy - z.shape[0] / 2)
        return s

    def _small(self, now: Climax, t: float) -> Image:
        """小さい変化。見出しの帯だけに、インクが走る。"""
        w, h = self.width, self.height
        u, left = t - now.t, ease((t - now.t - self._stay(now)) / _DRAIN)
        color = self.them if now.kind == "lost" else self.us
        s = self._chart(t, w)
        s[:HEAD] = (*self.us, 255)
        x, y = np.arange(w)[None], np.arange(h)[:, None]
        level = HEAD + 12 * (1 - left) * ease(u / 0.12)
        edge = level + dripping_edge(w, t, 7 * (1 - left))[None]
        front = ease(u / _OPEN) * (w + 60) - x + 0.6 * np.abs(y - 36)
        run = np.clip(front / 3, 0, 1)
        mask = (np.clip(edge - y + 0.5, 0, 1) * run).astype(np.float32)
        over(s, self.ink.liquid(mask, color, t, 18), 0, 0)
        text = self._fit("".join(now.rows), 54, w - 34)
        _slam(s, text, 16, HEAD / 2 + 4, u - 0.1)
        return s

    def _flood(self, now: Climax, t: float) -> Image:
        """グラフ全体を染めて、大見出しを出す。"""
        h, u, stay = self.height, t - now.t, self._stay(now)
        color = self.them if now.kind == "lost" else self.us
        # 自分の色があふれ始めてからの秒数
        v = u - _POP if now.kind == "wipe" else u
        wide = _WIDE * clamp((now.power - 0.3) / 0.5)
        out = ease((u - stay) / _DRAIN)
        k = back(u / 0.24) if u < 0.24 else 1 - out
        w = min(self.width + _WIDE + 12, round(self.width + wide * k))
        if v < _OPEN:
            s = self._bursting(now, t, v, w, color)
        elif out <= 0:
            s = self._pool(w, v, color)
        else:  # 流れ落ちて、いつものグラフが現れる
            s = self._chart(t, w)
            over(s, self._header(t, w), 0, 0)
            up = -40 + (h + 60) * out
            up = up + dripping_edge(w, t, 24 * (1 - out) + 4, 5)[None]
            y = np.arange(h)[:, None]
            mask = np.clip(y - up + 0.5, 0, 1).astype(np.float32)
            over(s, self._cut(self._pool(w, v, color), mask, color, t), 0, 0)
        shown = 1 - ease((u - stay + 0.06) / 0.16)
        if shown > 0:
            text = np.zeros((h, w, 4), np.uint8)
            full = self.width + wide
            first, second = now.rows
            _slam(text, self._fit(first, 82, full - 50), 22, 58, v - 0.08)
            _slam(text, self._fit(second, 136, full - 40), 18, 164, v - 0.16)
            over(s, text, 0, 0, shown)
        return s

    def _bursting(
        self, now: Climax, t: float, v: float, w: int, color: Color
    ) -> Image:
        s = self._board(t, w, HEAD, "", 0)
        x, y = self._tip(t, w)
        if now.kind == "wipe":
            low = s[HEAD + 26 :, :, :3]
            low[:] = (low * 0.28).astype(np.uint8)
            since = self.plan.three_down_since(now.t - 0.01)
            born = (
                [now.t] * 3
                if since is None
                else [since + 0.05 * i for i in range(3)]
            )
            self._beads(s, [*born, now.t], now.t, t)
            x, y = w * 0.5, 150.0
        if v > 0:
            over(s, self._burst(w, x, y, ease(v / _OPEN), color), 0, 0)
        if v > 0.12:
            fade = ease((v - 0.12) / (_OPEN - 0.12))
            over(s, self._pool(w, v, color), 0, 0, fade)
        return s

    def _tip(self, t: float, w: int) -> tuple[float, float]:
        """グラフの線の先。逆転の瞬間は、ここで2本が交わる。"""
        m, q, h = self.match, w / 400, self.height - HEAD
        a = clamp((t - m.zero) / (max(m.play[1], m.over) - m.zero))
        low = graph_floor(m, t)
        y = (h - 26 * q) * (100 - m.count("us", t)) / (100 - low)
        return 42 * q + (w - 54 * q) * a, HEAD + 13 * q + y

    def _pool(self, w: int, u: float, color: Color) -> Image:
        """あふれきった面。濃い色の上で、飛沫がつやと垂れを見せて動く。"""
        b, g, r = (int(c * 0.62) for c in color)
        full = np.ones((self.height, w), np.float32)
        s = self.ink.liquid(full, (b, g, r), u)
        z = self.ink.splat(int(50 + min(u, 2.6) * 34), color)
        k = 0.74 + 0.05 * ease(u / 1.5)
        z = sticker(
            cv2.resize(
                z, None, fx=k, fy=k, interpolation=cv2.INTER_AREA
            ).astype(np.uint8),
            0,
            3,
            5,
        )
        over(s, z, w * 0.60 - z.shape[1] / 2, 128 - z.shape[0] / 2)
        return s

    def _cut(self, s: Image, mask: Floats, color: Color, t: float) -> Image:
        """面を流れ落ちる形に切り抜き、切り口に厚みとつやを付ける。"""
        d = cv2.distanceTransform(
            (mask > 0.5).astype(np.uint8), cv2.DIST_L2, 5
        )
        q = _smooth(d / 30)[..., None]
        e = self.ink.liquid(mask, color, t, 22)
        col = e[..., :3] * (1 - q) + s[..., :3] * q
        return np.dstack([col, e[..., 3:]]).astype(np.uint8)

    def _burst(
        self, w: int, x: float, y: float, u: float, color: Color
    ) -> Image:
        """(x, y) から飛沫が広がって面を覆う。u は 0〜1。"""
        k = 0.35 + 3.4 * u**1.4
        m = np.array([[k, 0, x - 672 * k], [0, k, y - 384 * k]], np.float32)
        return cv2.warpAffine(
            self.ink.splat(int(14 + 41 * u**0.7), color),
            m,
            (w, self.height),
            flags=cv2.INTER_LINEAR,
        ).astype(np.uint8)

    def _beads(
        self, s: Image, born: Sequence[float], hit: float, t: float
    ) -> None:
        """相手色の玉。4つ目がそろった瞬間に、端から順に弾ける。"""
        for i, start in enumerate(born):
            v, u = t - start, t - hit - 0.03 * i
            if v < 0:
                continue
            if u < 0.03:
                r = 36 * max(0.05, back(v / 0.16))
                r *= 1 + 0.05 * math.sin(v * 24) * math.exp(-3 * v)
                r *= 1 + 0.18 * clamp(u / 0.03 + 1) * (u > -0.03)
                z = sticker(ball(r, self.them), 0, 4, 4)
            else:
                z = cv2.resize(
                    self.ink.splat(int(20 + 34 * clamp(u / 0.12)), self.them),
                    None,
                    fx=0.24,
                    fy=0.24,
                    interpolation=cv2.INTER_AREA,
                ).astype(np.uint8)
            over(s, z, 62 + 92 * i - z.shape[1] / 2, 164 - z.shape[0] / 2)

    def _lettering(self, text: str, size: int) -> Image:
        if (text, size) not in self._letters:
            stroke, font = max(5, size // 11), self.assets.font(size)
            a, b, c, d = font.getbbox(text, stroke_width=stroke)
            im = PILImage.new(
                "RGBA", (int(c - a) + 8, int(d - b) + 12), (0, 0, 0, 0)
            )
            draw = ImageDraw.Draw(im)
            for y, fill in ((8 - b, (18, 18, 22)), (4 - b, "white")):
                draw.text(
                    (4 - a, y),
                    text,
                    font=font,
                    fill=fill,
                    stroke_width=stroke,
                    stroke_fill=(18, 18, 22),
                )
            self._letters[text, size] = np.asarray(im)[
                ..., [2, 1, 0, 3]
            ].copy()
        return self._letters[text, size]

    def _fit(self, text: str, size: int, wide: float) -> Image:
        s = self._lettering(text, size)
        if s.shape[1] <= wide:
            return s
        return self._lettering(text, int(size * wide / s.shape[1]))


def graph_floor(match: MatchReading, t: float) -> float:
    """目盛りの下端。どちらかが50を下回ったら、50から0へ広げる。"""
    hit = min(
        (
            s.t
            for steps in (match.count_us, match.count_them)
            for s in steps
            if s.value < 50
        ),
        default=1e9,
    )
    return 50 * (1 - ease((t - hit) / 0.5))


def _slam(im: Image, s: Image, x: float, cy: float, u: float) -> None:
    """大きく入って、ぴたっと止まる。"""
    if u <= 0:
        return
    k = 1 + 0.35 * (1 - ease(u / 0.1))
    k += 0.07 * math.exp(-9 * u) * math.sin(38 * u)
    z = cv2.resize(s, None, fx=k, fy=k, interpolation=cv2.INTER_LINEAR).astype(
        np.uint8
    )
    over(im, z, x, cy - z.shape[0] / 2, clamp(u / 0.03))
