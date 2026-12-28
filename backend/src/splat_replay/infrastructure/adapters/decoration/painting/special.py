"""自分のスペシャルが満タンの間と使っている間、右上のゲージを大きくする。"""

from __future__ import annotations

import math
from functools import lru_cache
from typing import Literal

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import MatchReading, clamp

from ..reading.special_gauge import (
    CENTER,
    SpecialMoment,
    SpecialReading,
    gauge_icon,
)
from .character import AIM, Character, ping
from .compositing import (
    Color,
    Floats,
    Image,
    back,
    ease,
    filled,
    over,
    rotate,
    sticker,
    tint,
)
from .headline import INK
from .lettering import words

_CX, _CY = CENTER
_RADIUS = 93
_ZOOM = 1.22
_RIGHT = 1915  # 拡大の基準。画面の右上の角を動かさない
_FULL = 0.8  # はじけて開く秒数
_LEAST_USE = 2.4  # 目盛りが先に空になっても、発動からこの秒までは続ける
_OUT = 0.5  # 使い終わりにしぼむ秒数
# 発動から爆発までの秒。爆発に合わせてもう一度弾ける
_BOOMS = {"サメライド": 2.05}
_LAST = 157
_BLEED = 40  # 縁取りと影が届く幅
_FAR = 512  # 光の筋が届く、中心からのいちばん遠い距離

_State = Literal["off", "full", "hold", "use", "out"]


def _pale(c: Color, k: float) -> Color:
    b, g, r = (int(v + (255 - v) * k) for v in c)
    return b, g, r


@lru_cache(64)
def _star(r: int) -> Image:
    n = r * 8
    a = np.arange(8) * math.pi / 4
    q = np.where(np.arange(8) % 2, 0.22, 1.0) * n / 2
    m = np.zeros((n, n), np.uint8)
    pts = np.stack([n / 2 + q * np.cos(a), n / 2 + q * np.sin(a)], 1)
    cv2.fillPoly(m, [pts.astype(np.int32)], (255,), cv2.LINE_AA)
    m = cv2.resize(m, (r * 2, r * 2), interpolation=cv2.INTER_AREA)
    white = np.full((*m.shape, 3), 255, np.uint8)
    return sticker(np.dstack([white, m]).astype(np.uint8), 0, 3, 4)


@lru_cache(2)
def _free(text: bool) -> Floats:
    """画面の画素ごとの、描いてよい割合。text は「フルチャージ！」も空ける。"""
    y, x = np.mgrid[0:1080, 0:1920].astype(np.float32)
    keep = 1 - (1 - np.clip((x - 1572) / 34, 0, 1)) * np.clip(
        (135 - y) / 28, 0, 1
    )
    keep *= np.clip((x - 1432) / 60, 0, 1)
    if text:
        d = np.hypot((x - 1615) / 125, (y - 188) / 40)
        keep *= np.clip((d - 1) / 0.3, 0, 1)
    return keep


@lru_cache(1)
def _polar() -> tuple[Floats, Floats]:
    """中心からの距離と角度（度）。中心は (_FAR, _FAR)。"""
    y, x = np.mgrid[-_FAR : _FAR + 1, -_FAR : _FAR + 1].astype(np.float32)
    return np.hypot(x, y), np.degrees(np.arctan2(y, x))


class SpecialPainter:
    """name が None なら、名前の帯を出さない。"""

    def __init__(
        self,
        match: MatchReading,
        reading: SpecialReading,
        name: str | None,
        character: Character,
    ) -> None:
        self.match = match
        self.reading = reading
        self.name = name
        self.character = character
        self.us = character.match.us
        self.boom = _BOOMS.get(name or "")
        self._inks: dict[tuple[int, Color | None], Image] = {}
        # このコマで描く中心と、虹色の割合
        self._x, self._y = _CX, _CY
        self._mix = 0.0

    # ---- 状態 ----
    def _finish(self, m: SpecialMoment) -> float:
        """使い終わりの時刻。使っている間に倒れたら、そこで終わる。"""
        done = max(m.empty or m.end, m.end + _LEAST_USE)
        falls = [d.t for d in self.match.deaths if d.t > m.end]
        return min([done, *falls])

    def state(self, t: float) -> tuple[_State, float, float]:
        """(状態, 状態に入ってからの秒, 残量)。"""
        for m in self.reading.moments:
            if m.full <= t < m.end:
                u = t - m.full + (_FULL if m.resumed else 0)
                return ("full" if u < _FULL else "hold"), u, 1.0
            if m.how != "use":
                continue
            done = self._finish(m)
            if m.end <= t < done:
                i = int((t - m.end) * 60)
                left = m.left[i] if i < len(m.left) else 0.0
                return "use", t - m.end, left
            if done <= t < done + _OUT:
                return "out", t - done, 0.0
        return "off", 0.0, 0.0

    def _shown(self, src: Image) -> bool:
        """ゲージが画面にあるか。マップやデスの画面に装飾を残さない。"""
        a = np.linspace(0, 2 * math.pi, 180, endpoint=False)
        ring = src[
            (57 + 22 * np.sin(a)).astype(int),
            (1711 + 22 * np.cos(a)).astype(int),
        ].astype(int)
        yellow = (
            (ring[:, 2] > 180) & (ring[:, 1] > 180) & (ring[:, 0] < 110)
        ).mean()
        if yellow > 0.45:
            return True
        like = cv2.matchTemplate(
            gauge_icon(src, 4), self.reading.icon, cv2.TM_CCOEFF_NORMED
        )
        return float(like.max()) > 0.5

    def pose(self, t: float) -> tuple[float, float, float] | None:
        """喜ぶ姿勢。逆転・撃破の動きがあるときは None。"""
        m = self.match
        busy = any(0 <= t - e.t < 4.2 for e in m.swings) or any(
            -AIM <= t - h < 1.9 for h in m.strikes
        )
        kind, u, _ = self.state(t)
        if busy or kind in ("off", "out"):
            return None
        if kind == "full" or (kind == "hold" and u < 1.2):
            k = 0.14 * ease(u / 0.12) * ease((1.2 - u) / 0.3)
            return ping(148, 153, u * 24), k, 0
        if kind == "hold":
            if u >= 7:
                return None
            return ping(148, 150, u * 4), 0, 0.022 * abs(math.sin(u * 5))
        if u < 0.16:  # ためる
            return 150, 0, 0.09 * ease(u / 0.16)
        if u < 1.3:
            k = 0.1 * ease((u - 0.16) / 0.1) * ease((1.3 - u) / 0.3)
            return 156 + (u - 0.16) * 30, k, 0
        return 149, 0, 0.035 * math.exp(-(u - 1.3) * 7)

    # ---- 描画 ----
    def paint(self, im: Image, src: Image, t: float) -> None:
        """src は、何も重ねていない録画のコマ。"""
        kind, u, left = self.state(t)
        a, b = self.match.play
        if kind == "off" or not a + 0.6 <= t <= b or not self._shown(src):
            return
        self._mix = self._rainbow_share(kind, u)
        k = self._ink(im, kind, u, left)
        self._gauge(im, src, kind, u, k)
        if self.name:
            self._band(im, self.name, kind, u)

    def _place(self, k: float) -> None:
        self._x = round(_RIGHT + k * (_CX - _RIGHT))
        self._y = round(k * _CY)

    def _rainbow_share(self, kind: _State, u: float) -> float:
        """満タンの間は虹色。発動したら自チーム色へ移る。"""
        if kind in ("full", "hold"):
            return 1.0
        if kind != "use":
            return 0.0
        again = 0.0
        if self.boom:
            again = ease((u - (self.boom - 0.1)) / 0.12)
            again *= 1 - ease((u - (self.boom + 0.1)) / 0.25)
        return max(1 - ease((u - 0.45) / 0.3), again)

    def _ink(self, im: Image, kind: _State, u: float, left: float) -> float:
        """ゲージの後ろのインクと光。ゲージの拡大率を返す。"""
        us, hot, pale = self.us, _pale(self.us, 0.55), _pale(self.us, 0.06)
        text = kind == "full" or (kind == "hold" and u < 2.0)
        if kind == "full":  # はじけて開き、ゲージが跳ね上がる
            g = back(u / 0.25)
            k = 1 + (_ZOOM - 1) * g
            k += 0.14 * math.sin(math.pi * clamp(u / 0.45))
            self._place(k)
            fade = 0.95 * (1 - ease((u - 0.45) / 0.35))
            self._rays(im, u * 60, 130, 300 + 90 * ease(u / 0.25), fade, text)
            n = int(11 + 44 * clamp(u / 0.3) ** 0.7)
            turn = ease(u / 0.8)
            self._splash(im, n, pale, 255 * g, -20 + 40 * turn, 1, text)
            self._splash(
                im, n, hot, 195 * g, 25 - 30 * turn, 1, text, edge=False
            )
        elif kind == "hold":  # 脈打つインクの輪。長く抱えたら一段静かに
            calm = ease((u - 6) / 3)
            v = u - _FULL
            beat = math.sin(v * (7 - 3 * calm))
            k = _ZOOM * (1 + (0.025 - 0.015 * calm) * beat)
            self._place(k)
            self._rays(
                im, u * (22 - 14 * calm), 140, 285, 0.4 * (1 - calm), text
            )
            self._splash(
                im,
                70,
                pale,
                225 - 30 * calm + 9 * beat,
                20 + v * (14 - 9 * calm),
                1 - 0.1 * calm,
                text,
            )
            self._splash(
                im,
                96,
                hot,
                178 - 20 * calm - 7 * beat,
                -5 - v * (20 - 13 * calm),
                1,
                text,
                edge=False,
            )
        elif kind == "use":  # 爆発してから、残量に合わせて縮みながら燃える
            burst = 1 - ease(u / 0.6)
            flick = math.sin(u * 17)
            pop = 0.0
            if self.boom:
                pop = math.sin(math.pi * clamp((u - self.boom) / 0.35))
            k = _ZOOM + 0.18 * math.sin(math.pi * clamp(u / 0.4)) + 0.14 * pop
            self._place(k)
            self._rays(
                im,
                u * 90,
                135,
                290 + 190 * ease(u / 0.3),
                0.3 + 0.7 * burst,
                False,
            )
            base = 185 + 55 * left + 110 * pop
            jump = 130 * math.sin(math.pi * clamp(u / 0.55))
            self._splash(
                im,
                40 + int(u * 24) % 30,
                pale,
                base + 8 * flick + jump,
                u * 130,
                1,
                False,
            )
            self._splash(
                im,
                30 + int(u * 36) % 30,
                hot,
                base * 0.8 - 7 * flick,
                -u * 190,
                1,
                False,
                edge=False,
            )
        else:  # しぼんで元の大きさへ
            w = ease(u / _OUT)
            k = _ZOOM - (_ZOOM - 1) * w
            self._place(k)
            self._splash(
                im,
                120,
                pale,
                215 * (1 - 0.6 * w),
                40 * u / _OUT,
                1 - w,
                False,
            )
        rim = 1 if kind != "out" else 1 - ease(u / _OUT)
        self._ring(im, _RADIUS * k + 9, 16, INK, rim)
        self._ring(im, _RADIUS * k + 8, 9, _pale(us, 0.1), rim)
        self._ring(im, _RADIUS * k + 4, 2.5, (255, 255, 255), rim)
        return k

    def _gauge(
        self, im: Image, src: Image, kind: _State, u: float, k: float
    ) -> None:
        self._enlarge(
            im,
            src,
            k,
            button=kind in ("full", "hold") or (kind == "use" and u < 0.3),
        )
        if kind == "full":
            wave = ease(u / 0.45)
            self._ring(
                im,
                _RADIUS * k + 20 + 200 * wave,
                12 * (1 - wave) + 1,
                (255, 255, 255),
                1 - ease((u - 0.2) / 0.3),
            )
            for i in range(9):
                a = math.radians(55 + 19 * i)
                d = _RADIUS * k + 20 + 150 * ease(u / 0.5)
                x, y = self._x + d * math.cos(a), self._y + d * math.sin(a)
                over_text = math.hypot((x - 1615) / 140, (y - 188) / 55) <= 1
                if not (x < 1600 and y < 130) and not over_text:
                    fade = 1 - ease((u - 0.45) / 0.3)
                    self._put_star(im, x, y, 30 - 10 * (i % 2), fade)
        elif kind == "hold":
            self._twinkle(im, u, 0.8 - 0.45 * ease((u - 6) / 3))
        elif kind == "use":
            starts = (0.0, 0.14, *((self.boom,) if self.boom else ()))
            for start in starts:
                w = (u - start) / 0.5
                if 0 <= w < 1:
                    self._ring(
                        im,
                        _RADIUS * k + 10 + 330 * ease(w),
                        18 * (1 - w) + 2,
                        _pale(self.us, 0.7),
                        1 - ease(w),
                    )
            self._twinkle(im, u, 2.0)
        if kind == "full" or (kind == "hold" and u < 2.0):
            self._full_text(im, src)

    def _drop(self, n: int, color: Color | None) -> Image:
        """飛沫の n コマ目を正方形にそろえたもの。color が無ければ虹色。"""
        key = min(n, _LAST), color
        if key in self._inks:
            return self._inks[key]
        if len(self._inks) > 200:
            self._inks.clear()
        lum = self.character.assets.splat[key[0]].astype(np.float32)
        a = np.clip((lum - 22) / 60, 0, 1)
        ys, xs = np.where(a > 0.24)
        area = np.s_[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
        if color is not None:
            whole = np.dstack([tint(np.maximum(lum, 95), color), a * 255])
            made = cv2.resize(
                whole.astype(np.uint8)[area],
                (480, 480),
                interpolation=cv2.INTER_AREA,
            ).astype(np.uint8)
        else:
            lum, a = (
                cv2.resize(v[area], (480, 480), interpolation=cv2.INTER_AREA)
                for v in (lum, a)
            )
            y, x = np.mgrid[-240:240, -240:240]
            hue = np.degrees(np.arctan2(y, x)) % 180
            shade = np.clip(np.maximum(lum, 95) / 192, 0, 1) ** 1.35
            hsv = np.dstack(
                [
                    hue,
                    np.full(lum.shape, 190.0),
                    255 * np.clip(shade * 1.08, 0, 1),
                ]
            ).astype(np.uint8)
            col = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR).astype(np.float32)
            hi = np.clip((lum - 206) / 45, 0, 1)[..., None] * 0.75
            made = np.dstack([col * (1 - hi) + 255 * hi, a * 255]).astype(
                np.uint8
            )
        self._inks[key] = made
        return made

    @staticmethod
    def _clear(s: Image, x0: int, y0: int, text: bool) -> None:
        """編成・カウント・「リード！」札・「フルチャージ！」の上を空ける。"""
        h, w = s.shape[:2]
        left, top = max(0, x0), max(0, y0)
        right, bottom = min(1920, x0 + w), min(1080, y0 + h)
        if left >= right or top >= bottom:
            return
        a = s[top - y0 : bottom - y0, left - x0 : right - x0, 3]
        a[:] = (a * _free(text)[top:bottom, left:right]).astype(np.uint8)

    def _splash(
        self,
        im: Image,
        n: int,
        color: Color,
        radius: float,
        degrees: float,
        opacity: float,
        text: bool,
        *,
        edge: bool = True,
    ) -> None:
        if radius < 20 or opacity <= 0:
            return
        w = self._mix
        s = self._drop(n, None if w >= 1 else color)
        if 0 < w < 1:
            mixed = cv2.addWeighted(self._drop(n, None), w, s, 1 - w, 0)
            s = mixed.astype(np.uint8)
        k = 2 * radius / s.shape[0]
        s = cv2.resize(s, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        s = rotate(s.astype(np.uint8), degrees)
        grow = 24 if edge else 0  # 縁取りで四方に増える幅
        x0 = round(self._x - s.shape[1] / 2) - grow
        y0 = round(self._y - s.shape[0] / 2) - grow
        if edge:
            # 画面の外は描かない。縁と影がにじむ分だけ余分に残す
            top = max(0, -y0 - grow - _BLEED)
            right = max(1, 1920 - x0 - grow + _BLEED)
            s = sticker(s[top:, :right], 4, 4, 8)
            y0 += top
        self._clear(s, x0, y0, text)
        over(im, s, x0, y0, opacity)

    def _rays(
        self,
        im: Image,
        degrees: float,
        r0: float,
        r1: float,
        opacity: float,
        text: bool,
    ) -> None:
        """ゲージから噴き出す光の筋。"""
        if opacity <= 0:
            return
        x0 = max(0, int(self._x - r1))
        y1 = min(1080, int(self._y + r1))
        area = np.s_[
            _FAR - self._y : _FAR - self._y + y1,
            _FAR - self._x + x0 : _FAR - self._x + 1920,
        ]
        d, angle = (v[area] for v in _polar())
        turn = angle + degrees
        a = np.clip(np.cos(np.radians(turn * 14)) * 1.8 - 0.7, 0, 1)
        a *= np.clip((d - r0) / 25, 0, 1)
        a *= np.clip((r1 - d) / (r1 - r0) * 1.6, 0, 1) * opacity * 255
        s = filled(a.shape[0], a.shape[1], _pale(self.us, 0.45))
        s[..., 3] = a.astype(np.uint8)
        self._clear(s, x0, 0, text)
        over(im, s, x0, 0)

    def _ring(
        self, im: Image, r: float, w: float, color: Color, opacity: float
    ) -> None:
        if opacity <= 0:
            return
        n = int(r + w + 4)
        big = np.zeros((n * 4, n * 4), np.uint8)
        thick = max(1, int(w * 2))
        cv2.circle(big, (n * 2, n * 2), int(r * 2), (255,), thick, cv2.LINE_AA)
        # 画面の外は、縮める前に捨てる
        left, top = max(0, n - self._x), max(0, n - self._y)
        x0, y0 = self._x - n + left, self._y - n + top
        wide, tall = min(1920 - x0, 2 * n - left), 2 * n - top
        s = filled(tall, wide, color)
        s[..., 3] = cv2.resize(
            big[top * 2 :, left * 2 : (left + wide) * 2],
            (wide, tall),
            interpolation=cv2.INTER_AREA,
        )
        self._clear(s, x0, y0, False)
        over(im, s, x0, y0, opacity)

    def _enlarge(
        self, im: Image, src: Image, k: float, *, button: bool
    ) -> None:
        """録画のゲージそのものを拡大する。残量はこの画素が示す。"""
        x0 = 1640
        roi = src[:250, x0:1920]
        m = np.zeros(roi.shape[:2], np.uint8)
        cv2.circle(m, (_CX - x0, _CY), _RADIUS, (255,), -1, cv2.LINE_AA)
        cv2.circle(m, (1711 - x0, 57), 31, (255,), -1, cv2.LINE_AA)
        if button:  # 「押しこみ」の案内
            b, g, r = cv2.split(roi)
            white = (cv2.min(cv2.min(b, g), r) > 200).astype(np.uint8)
            dark = (cv2.max(cv2.max(b, g), r) < 70).astype(np.uint8)
            kernel = np.ones((7, 7), np.uint8)
            label = white & cv2.dilate(dark, kernel)
            label[:126] = label[154:] = 0
            label[:, : 1822 - x0] = label[:, 1902 - x0 :] = 0
            if label.sum() > 250:
                cv2.circle(m, (1861 - x0, 191), 27, (255,), -1, cv2.LINE_AA)
                shape = (label * 255).astype(np.uint8)
                m = np.maximum(m, cv2.dilate(shape, kernel))
        s = cv2.resize(
            np.dstack([roi, m]),
            None,
            fx=k,
            fy=k,
            interpolation=cv2.INTER_CUBIC,
        ).astype(np.uint8)
        over(im, s, _RIGHT - (_RIGHT - x0) * k, 0)

    @staticmethod
    def _full_text(im: Image, src: Image) -> None:
        """拡大した円盤に隠れる「フルチャージ！」を手前に戻す。"""
        x0, y0, x1, y1 = 1508, 156, 1736, 218
        roi = src[y0:y1, x0:x1]
        white = (roi.min(-1) > 205).astype(np.uint8)
        dark = (roi.max(-1) < 70).astype(np.uint8)
        y, x = np.mgrid[y0:y1, x0:x1]
        white[np.hypot(x - _CX, y - _CY) < _RADIUS - 7] = 0
        body = white & cv2.dilate(dark, np.ones((9, 9), np.uint8))
        for _ in range(8):  # 縁で見つけた白を、太い画の内側まで広げる
            body = cv2.dilate(body, np.ones((3, 3), np.uint8)) & white
        if body.sum() < 600:
            return
        shape = (body * 255).astype(np.uint8)
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (17, 17))
        halo = np.zeros((*roi.shape[:2], 4), np.uint8)
        halo[..., :3] = INK
        halo[..., 3] = cv2.dilate(shape, kernel)
        over(im, halo, x0, y0)
        letters = cv2.dilate(shape, np.ones((7, 7), np.uint8))
        over(im, np.dstack([roi, letters]).astype(np.uint8), x0, y0)

    @staticmethod
    def _put_star(
        im: Image, x: float, y: float, r: float, opacity: float = 1.0
    ) -> None:
        if r >= 4:
            s = _star(int(r))
            over(im, s, x - s.shape[1] / 2, y - s.shape[0] / 2, opacity)

    def _twinkle(self, im: Image, u: float, speed: float) -> None:
        for i, degrees in enumerate((100, 140, 172, 62, 205)):
            p = (u * speed + i * 0.23) % 1
            if p >= 0.4:
                continue
            d = _RADIUS * _ZOOM + 30 + 34 * (i % 2)
            a = math.radians(degrees)
            x, y = self._x + d * math.cos(a), self._y + d * math.sin(a)
            if not (x < 1600 and y < 130):
                self._put_star(im, x, y, 24 * math.sin(p / 0.4 * math.pi))

    def _band(self, im: Image, name: str, kind: _State, u: float) -> None:
        """満タンと発動で大きく名乗り、ほかは小さく残る帯。"""
        if kind == "full":
            size, w = 56, 440 * back(clamp(u / 0.3))
        elif kind == "hold":
            small = ease((u - 1.2) / 0.4)
            size, w = round(56 - 20 * small), 440 - 140 * small
        elif kind == "use":
            big = ease(u / 0.15) * (1 - ease((u - 1.1) / 0.4))
            size, w = round(36 + 34 * big), 300 + 190 * big
        else:  # しぼむゲージと一緒に引っこむ
            size, w = 36, 300 * (1 - ease(u / _OUT))
        if w <= 60:
            return
        h = size * 1.35
        cy = self._y / _CY * 228 + 12 + h / 2  # 円盤と縁のすぐ下
        self._strip(im, cy, w, h)
        text = name + ("！" if kind != "hold" else "")
        s = words(self.character.assets.font, text, size, INK)
        k = min(1.0, (w - 30) / s.shape[1])
        s = cv2.resize(s, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
        over(
            im,
            s.astype(np.uint8),
            1920 - w / 2 - s.shape[1] / 2 + 8,
            cy - s.shape[0] / 2,
        )

    def _strip(self, im: Image, cy: float, w: float, h: float) -> None:
        """左へ伸びる帯。左端は斜めに切り、右端は画面の外へ抜ける。"""
        x0 = 1920 - w
        pts = np.array(
            [
                [x0 + h * 0.45, cy - h / 2 - 8],
                [1940, cy - h / 2],
                [1940, cy + h / 2],
                [x0, cy + h / 2 + 8],
            ],
            np.int32,
        )
        ox = max(0, int(pts[:, 0].min()) - 14)
        oy = max(0, int(pts[:, 1].min()) - 14)
        roi = im[oy : int(pts[:, 1].max()) + 15, ox:]
        for grow, c in ((12, INK), (7, (255, 255, 255)), (0, self.us)):
            m = np.zeros(roi.shape[:2], np.uint8)
            cv2.fillPoly(m, [pts - (ox, oy)], (255,), cv2.LINE_AA)
            if grow:
                kernel = cv2.getStructuringElement(
                    cv2.MORPH_ELLIPSE, (2 * grow + 1, 2 * grow + 1)
                )
                m = cv2.dilate(m, kernel).astype(np.uint8)
            solid = np.full(roi.shape, c, np.uint8)
            cv2.copyTo(solid, (m == 255).astype(np.uint8), roi)
            at = (m > 0) & (m < 255)
            a = (m[at] / 255.0)[:, None]
            roi[at] = (np.array(c) * a + roi[at] * (1 - a) + 0.5).astype(
                np.uint8
            )
