"""個人リザルト。ソマルが元の画面を丸のみして、新しい画面を吐き出す。"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import cv2
import numpy as np

from splat_replay.domain.services.match_result import Pattern

from ..props import ResultPlan
from .compositing import Image, ease, over
from .result_duel import draw_all, draw_duel, draw_regular, draw_revenge
from .result_film import draw_highlight, draw_overtime
from .result_print import (
    draw_card,
    draw_cover,
    draw_news,
    draw_receipt,
    draw_wanted,
)
from .result_show import draw_alive, draw_gold, draw_huge, draw_shark
from .result_view import ResultView
from .stage import H, Stage, W, grow

_HOLD, _OPEN = 0.42, 0.72  # ほおばる・吐き出すまでの秒
_MOUTH = (610, 640)
_DRAW: dict[Pattern, Callable[[Image, ResultView, float], None]] = {
    "news": draw_news,
    "hi": draw_highlight,
    "extra": draw_overtime,
    "revenge": draw_revenge,
    "regular": draw_regular,
    "cover": draw_cover,
    "jaws": draw_shark,
    "alive": draw_alive,
    "gold": draw_gold,
    "duel": draw_duel,
    "receipt": draw_receipt,
    "huge": draw_huge,
    "all": draw_all,
    "card": draw_card,
    "want": draw_wanted,
}


class ResultPainter:
    def __init__(self, stage: Stage, plan: ResultPlan, source: Path) -> None:
        self.stage = stage
        self.plan = plan
        self.view = ResultView(stage, plan, source)

    def paint(self, im: Image, t: float) -> None:
        u = t - self.plan.begin
        if self.plan.late and u >= _HOLD:  # 残りが短いので、ほおばる間を飛ばす
            u += _OPEN - _HOLD
        if u < 0:
            return
        if u < _OPEN:
            self._swallow(im, u)
            return
        w = u - _OPEN
        draw = _DRAW[self.plan.pattern]
        if w >= 0.3:
            draw(im, self.view, w)
            return
        before = im.copy()  # 口から広がるインクの形で、新しい画面が現れる
        self._swallow(before, _OPEN - 0.001)
        draw(im, self.view, w)
        y, x = np.mgrid[0:H, 0:W].astype(np.float32)
        dx, dy = x - 760, y - 420
        a = np.arctan2(dy, dx)
        wave = 1 + 0.16 * np.sin(7 * a + 1) + 0.10 * np.sin(13 * a)
        d = 1750 * ease(w / 0.28) * wave - np.hypot(dx, dy)
        f = np.clip(d, 0, 1)[..., None]
        edge = np.clip(d + 70, 0, 1)[..., None] * (1 - f)
        mixed = before * (1 - f) + im * f
        im[:] = (mixed * (1 - edge) + 255 * edge).astype(np.uint8)

    def _swallow(self, im: Image, u: float) -> None:
        s = self.stage
        if u >= _HOLD:  # ほおばって震える
            a = (u - _HOLD) / (_OPEN - _HOLD)
            im[:] = s.rays(s.us, 760, 620)
            k = 0.96 + 0.16 * a**2 + 0.05 * np.sin(a * 26) * a
            x = 760 + 9 * np.sin(u * 95) * a
            grow(im, s.pose("full", s.us, 1000), float(x), 1120, float(k))
            return
        k = 1 - ease(u / _HOLD) ** 1.3
        old = cv2.resize(im, (960, 540), interpolation=cv2.INTER_AREA)
        mx, my = _MOUTH[0] / 2, _MOUTH[1] / 2
        y, x = np.mgrid[0:540, 0:960].astype(np.float32)
        dx, dy = x - mx, y - my
        d = np.hypot(dx, dy)
        z = 1 / max(k, 0.015) ** (1 + d / 900)
        turn = 2.6 * (1 - k) * np.exp(-d / 420)
        c, n = np.cos(turn), np.sin(turn)
        opaque = np.full((540, 960), 255, np.uint8)
        q = cv2.remap(
            np.dstack([old, opaque]),
            (mx + (dx * c - dy * n) * z).astype(np.float32),
            (my + (dx * n + dy * c) * z).astype(np.float32),
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(0, 0, 0, 0),
        ).astype(np.uint8)
        back_ = cv2.resize(s.rays(s.us, *_MOUTH), (960, 540)).astype(np.uint8)
        over(back_, q, 0, 0)
        im[:] = cv2.resize(back_, (W, H), interpolation=cv2.INTER_CUBIC)
        # 口の位置を渦の中心に合わせる
        body = s.pose("gape", s.us, 1000)
        g = ease(u / 0.12)
        over(
            im,
            body,
            _MOUTH[0] - body.shape[1] * 0.545,
            _MOUTH[1] - body.shape[0] * 0.425 + 900 * (1 - g),
        )
        # 吸い込む絵は、口の中では手前に見せる
        inside = np.zeros((540, 960), np.float32)
        at = (_MOUTH[0] // 2, _MOUTH[1] // 2)
        cv2.ellipse(inside, at, (52, 75), 12, 0, 360, (1.0,), -1, cv2.LINE_AA)
        soft = cv2.GaussianBlur(inside, (0, 0), 7)
        q[..., 3] = (q[..., 3] * soft * g).astype(np.uint8)
        large = cv2.resize(q, (W, H), interpolation=cv2.INTER_LINEAR)
        over(im, large.astype(np.uint8), 0, 0)
