"""ドリンクを飲むと、ソマルに翼が生え、たおすたびに進化する。"""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache

import cv2
import numpy as np
from PIL import Image as PILImage
from PIL import ImageDraw

from splat_replay.domain.models.match_reading import MatchReading, clamp

from ..reading.drinks import STANDARD_SECONDS, DrinkEffect, DrinkReading
from .character import Character
from .compositing import (
    Color,
    Image,
    back,
    ease,
    over,
    rotate,
    scale,
    sticker,
)
from .knockout import KnockoutScene
from .wings import FALL, POP, Wings, evolutions, foam, light

_HOLD = 1.75  # 決めポーズの終わり
_SHOULDER = (208, 253)  # 肩甲骨の位置。ソマルの描画枠の中、倍率1のとき
_CAN = (130, 230)

# 一言を、出てからの秒と残りの秒を渡して出す
Shout = Callable[[Image, str, float, float, float], None]


@lru_cache(256)
def _can(color: Color, level: float, phase: float) -> Image:
    """炭酸の缶。level は中身の残り。4倍で描いて縮める。"""
    q = 4
    w, h = _CAN[0] * q, _CAN[1] * q
    top, bottom = 26 * q, h - 22 * q
    im = PILImage.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    metal = (214, 220, 226, 255)
    d.rectangle((0, top, w, bottom), fill=(30, 28, 34, 255))
    surface = top + (bottom - top) * (1 - level)
    if level > 0.01:
        wave = [
            (float(x), float(surface + 5 * q * np.sin(x / w * 6.3 + phase)))
            for x in np.linspace(0, w, 60)
        ]
        d.polygon([*wave, (w, bottom), (0, bottom)], fill=(*color[::-1], 255))
        for k in range(26):
            rise = k * 0.618 + phase * 0.11 * (1 + k % 3 * 0.4)
            y = bottom - rise % 1 * (bottom - surface)
            x, s = w * ((k * 0.377) % 1), (2 + k % 4 * 1.4) * q
            if y > surface + 8 * q:
                d.ellipse(
                    (x - s, y - s, x + s, y + s),
                    fill=(*light(color, 0.6)[::-1], 255),
                )
        d.line(wave, fill=(255, 255, 255, 255), width=5 * q)
    for i in range(3):  # 上向きの山形。ゲームの効果中の印と同じ意味
        y = top + (bottom - top) * (0.30 + 0.22 * i)
        a, t, m = 30 * q, 17 * q, w / 2
        lit = 255 if int(phase * 1.6) % 3 == 2 - i else 215
        d.polygon(
            [
                (m - a, y + a * 0.8),
                (m, y),
                (m + a, y + a * 0.8),
                (m + a, y + a * 0.8 + t),
                (m, y + t),
                (m - a, y + a * 0.8 + t),
            ],
            fill=(255, 255, 255, lit),
            outline=(18, 18, 22, 255),
            width=2 * q,
        )
    d.polygon([(9 * q, 9 * q), (w - 9 * q, 9 * q), (w, top), (0, top)], metal)
    d.rounded_rectangle(
        (5 * q, 2 * q, w - 5 * q, 12 * q), 5 * q, fill=(240, 243, 246, 255)
    )
    foot = h - 6 * q
    d.polygon(
        [(0, bottom), (w, bottom), (w - 10 * q, foot), (10 * q, foot)], metal
    )
    a4 = np.asarray(im)[..., [2, 1, 0, 3]].astype(np.float32)
    x = np.linspace(0, 1, w)[None, :, None]  # 円筒の陰影
    a4[..., :3] *= 1 - 0.42 * np.clip(np.abs(x - 0.5) * 2, 0, 1) ** 3
    shine = np.exp(-(((x - 0.2) / 0.05) ** 2)) * 0.42
    a4[..., :3] += (255 - a4[..., :3]) * shine
    return cv2.resize(
        a4.clip(0, 255).astype(np.uint8), _CAN, interpolation=cv2.INTER_AREA
    ).astype(np.uint8)


class DrinkPainter:
    def __init__(
        self,
        match: MatchReading,
        drinks: DrinkReading,
        character: Character,
        knockout: KnockoutScene,
        talking: Callable[[float, float], bool],
        shout: Shout,
    ) -> None:
        self.match = match
        self.drinks = drinks
        self.character = character
        self.knockout = knockout
        # a〜b の間に実況の字幕が出るか
        self._talking = talking
        self._shout = shout
        self._wings = Wings(character.assets, match.us)

    def _state(self, t: float) -> tuple[str, float, DrinkEffect | None]:
        """(状態, 経過, 効果)。on 効果中・death/time 切れた直後。"""
        m = self.match
        if m.zero <= t < m.play[1]:
            for e in self.drinks.mine:
                if e.start <= t < e.end:
                    return "on", t - e.start, e
            for e in self.drinks.mine:
                if e.end <= t < e.end + FALL:
                    return e.how, t - e.end, e
        return "off", 0.0, None

    def _shoulder(self, t: float) -> tuple[float, float, float]:
        """ソマルの倍率と、画面での肩甲骨の位置。"""
        k = 1 + self.character.pose(t)[1]
        grow = self.character.surge(t, k)
        x = -2 - 12 * grow + _SHOULDER[0] * k
        return k, x, 8 - 33 * k + 172 * grow + _SHOULDER[1] * k

    def before(self, im: Image, t: float) -> None:
        """翼を描き、決めポーズの間だけ姿勢を差し替える。"""
        kind, u, effect = self._state(t)
        if effect is None:
            return
        if kind == "time":  # 段階の高い翼は、ソマルの後ろで消える
            self._leave(im, t, u, effect, behind=True)
        if kind != "on" or u < POP:
            return
        big = u < _HOLD
        if big:  # 跳び上がりの原画を使う
            n = 154 + min(24 * (u - POP), 46) if u < _HOLD - 0.12 else 60
            self.character.forced_pose = (n, 0.06, 0)
        k, x, y = self._shoulder(t)
        # マップを開いている間は、ソマルと一緒に引っこむ
        slide = self.knockout.slide(t)
        if slide >= 1:
            return
        if big:
            y -= 40 * ease((u - POP) / 0.15) * ease((_HOLD - u) / 0.2)
        size = (0.46 if big else 0.42) * k
        size *= max(0.05, back((u - POP) / 0.3))
        past = [q for q in evolutions(effect, self.match.strikes) if q <= t]
        self._wings.draw(
            im,
            len(past),
            t - past[-1] if past else 0.0,
            (x - 460 * slide, y),
            size,
            u * (2.08 if big else 1.0),
            t,
        )

    def _leave(
        self,
        im: Image,
        t: float,
        u: float,
        effect: DrinkEffect,
        *,
        behind: bool,
    ) -> None:
        fallen = effect.how == "death"
        level = len(evolutions(effect, self.match.strikes))
        slide = 0.0 if fallen else self.knockout.slide(t)
        # デス中のソマルはその場にいるので、動かさない
        if behind != (not fallen and level >= 2) or slide >= 1:
            return
        _, x, y = self._shoulder(t)
        seconds = effect.end - effect.start
        at = x - 460 * slide, y
        self._wings.leave(im, u, level, at, seconds, fallen)

    def after(self, im: Image, t: float) -> None:
        """いつもの演出の後に、泡・缶・一言・散る羽根を描く。"""
        self.character.forced_pose = None
        kind, u, effect = self._state(t)
        slide = self.knockout.slide(t)
        if kind != "on":
            self._quick_return(im, t)
        if effect is None:
            self._mates(im, t, slide)
        elif kind == "on":
            if slide < 1:
                self._on(im, t, u, slide)
        elif kind == "death" or slide < 1:
            dx = 0.0 if kind == "death" else -460 * slide
            self._leave(im, t, u, effect, behind=False)
            if u < 0.6:
                seconds = effect.end - effect.start
                left = clamp(1 - seconds / STANDARD_SECONDS)
                self._small_can(im, left, 1, 0, dx, u)

    def _on(self, im: Image, t: float, u: float, slide: float) -> None:
        us, dx = self.match.us, -460 * slide
        if POP - 0.12 <= u < POP + 0.5:  # 変わる瞬間を泡でつなぐ
            self._burst(im, u - POP + 0.12, dx)
        if u < POP:  # 缶が降ってきて、口元へ傾く
            tip = ease((u - 0.2) / 0.2)
            can = sticker(_can(us, 1.0, round(u * 3, 1)), 5, 5, 8)
            c = rotate(can, 5 - 40 * tip)
            y = 230 - c.shape[0] / 2 - 380 * (1 - ease(u / 0.16))
            over(im, c, 372 - 40 * tip + dx - c.shape[1] / 2, y)
            return
        lean = self.character.pose(t)[1] if u >= _HOLD else 0.0
        push = 190 * max(0.0, lean)
        self._small_can(
            im,
            clamp(1 - u / STANDARD_SECONDS),
            back((u - POP) / 0.3),
            round(u * 3, 1),
            dx + push,
            0,
        )
        # 実況の字幕を優先する
        if u < 1.9 and slide <= 0.6 and not self._talking(t, t):
            self._shout(im, "パワーアップ！", t, u - POP, 1.9 - u)

    def _burst(self, im: Image, v: float, dx: float) -> None:
        r, far = np.random.default_rng(2), ease(v / 0.4)
        angle, share = r.uniform(0, 6.28, 34), r.uniform(0.45, 1, 34)
        size = r.uniform(0.4, 1, 34) * 46 * (1 - v / 0.62) * min(1, v / 0.08)
        dots = [
            (
                206 + dx + float(np.cos(a)) * d * (60 + 190 * far),
                215 + float(np.sin(a)) * d * (60 + 170 * far),
                float(s),
            )
            for a, d, s in zip(angle, share, size, strict=True)
        ]
        # 小さい泡は縁の黒だけが残るので描かない
        big = [q for q in dots if q[2] > 6]
        foam(im, big, light(self.match.us, 0.55))

    def _quick_return(self, im: Image, t: float) -> None:
        """効果中にやられて、早く復活したときの一言。"""
        for e in self.drinks.mine:
            if e.how != "death":
                continue
            # ふつうの復活は5.4秒以上、効果中は2.4〜4.6秒だった
            back_at = next(
                (
                    b
                    for a, b in self.match.own_knockouts
                    if abs(a - e.end) < 0.6 and b - a < 5.0
                ),
                None,
            )
            if back_at is None:
                continue
            start = max(
                [back_at] + [b for a, b in self.match.hide if a <= back_at < b]
            )
            end = start + 1.6
            if (
                end < self.match.play[1]
                and start <= t < end
                and self.knockout.slide(t) <= 0.6
                and not self._talking(start, end)
            ):
                self._shout(im, "はやい復活！", t, t - start, end - t)

    def _mates(self, im: Image, t: float, slide: float) -> None:
        """味方のだれかが飲んだ瞬間だけ、小さい缶が弾む。"""
        if slide >= 0.5 or not self.match.zero <= t < self.match.play[1]:
            return
        for start in self.drinks.mates:
            v = t - start
            if not 0 <= v < 1.4:
                continue
            can = _can(self.match.us, 1.0, round(v * 3, 1))
            size = 0.46 * max(0.05, back(v / 0.25))
            c = sticker(scale(can, size), 4, 4, 5)
            bounce = 34 * abs(np.sin(v * 6)) * np.exp(-v * 2)
            y = 290 - c.shape[0] / 2 - bounce
            over(im, c, 385 - c.shape[1] / 2, y, ease((1.4 - v) / 0.2))

    def _small_can(
        self,
        im: Image,
        level: float,
        k: float,
        phase: float,
        dx: float,
        gone: float,
    ) -> None:
        """ソマルの横の小さい缶。中身が残り時間。

        実際の終わりには合わせない（デスの予告になるため）。
        """
        can = scale(
            _can(self.match.us, round(level, 2), phase), 0.56 * max(0.05, k)
        )
        c = rotate(sticker(can, 4, 4, 6), 6 - 150 * gone)
        x = 392 + dx - c.shape[1] / 2 - 50 * gone
        y = 296 - c.shape[0] / 2 + 900 * gone**2 - 160 * gone
        over(im, c, x, y, 1 - ease((gone - 0.35) / 0.25))
