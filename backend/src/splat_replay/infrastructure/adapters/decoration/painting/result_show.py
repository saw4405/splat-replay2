"""舞台や映画に見立てたリザルト。金メダル・生存記録・巨大数字・サメ映画。"""

from __future__ import annotations

import cv2
import numpy as np

from .compositing import (
    Color,
    Image,
    back,
    ease,
    fit,
    over,
    rotate,
    sticker,
)
from .headline import INK
from .lettering import KEY, WHITE, block, words
from .result_view import ResultView
from .stage import H, W, drop, grow, paste, rise, shade, slide, stretch


def draw_gold(im: Image, view: ResultView, w: float) -> None:
    """表彰が3つとも金。暗い会場の表彰台に主役が立つ。"""
    s, c = view.stage, view.stage.main
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    lit = np.zeros((H, W), np.float32)
    for sx, lean in ((300, 0.52), (1620, -0.52), (960, 0.0)):
        k = ease((w - 0.05) / 0.25)
        d = np.abs(x - sx - lean * y * 1.2 * k) / (60 + y * 0.24)
        lit += np.clip(1 - d, 0, 1) * (1 - y / 1500)
    glow = (0.20 + 0.75 * np.clip(lit, 0, 1.15))[..., None]
    im[:] = (np.array(c, np.float32) * glow).clip(0, 255).astype(np.uint8)
    up = ease(w / 0.25)
    medals = s.medals()
    for i, (cx, top, late) in enumerate(
        ((960, 690, 0.42), (360, 800, 0.56), (1560, 800, 0.70))
    ):  # 台の前面に表彰の札を張る
        t = round(top + 500 * (1 - up))
        a, b = cx - 298, cx + 298
        cv2.rectangle(im, (a, t), (b, H), shade(c, 0.42), -1)
        cv2.rectangle(im, (a, t), (b, t + 26), shade(c, 0.95, 12), -1)
        cv2.rectangle(im, (a, t), (b, H + 20), INK, 7)
        if i < len(medals):
            z = fit(stretch(medals[i], 1.55, smooth=True), 540)
            drop(im, sticker(z, 0, 4, 8), cx, t + 118, w - late, 2.0)
    fall = 700 * (1 - ease((w - 0.15) / 0.2))
    grow(im, s.person("me", 640), 960, 715 - fall, 1)
    mate = s.pose("medal", s.us, 500) if s.won else s.mate(420)
    grow(im, mate, 330, 832, back((w - 0.5) / 0.25) if w > 0.5 else 0)

    def praise() -> Image:
        out: list[Image] = []
        for q in (
            fit(words(s.font, "ぜんぶ", 150, stroke=16), 520),
            fit(words(s.font, "金！", 250, None, KEY, stroke=22), 520),
        ):
            row = np.zeros((q.shape[0], 520, 4), np.uint8)
            left = (520 - q.shape[1]) // 2
            row[:, left : left + q.shape[1]] = q
            out.append(row)
        return np.vstack(out).astype(np.uint8)

    drop(im, s.once("praise", praise), 1575, 560, w - 0.85, 2.2)
    s.answer(im, w - 0.95, 960, 1020, 1300)


def draw_alive(im: Image, view: ResultView, w: float) -> None:
    """1試合を1本のインクの道にして、たおされなかった区間を光らせる。"""
    s, m, us = view.stage, view.stage.match, view.stage.us
    a, b = view.plan.life
    n = int(b - a)
    im[:] = (s.rays(us, 960, 1500, dots=False) * 0.34).astype(np.uint8)

    def at_x(t: float) -> float:
        return 90 + 1530 * (t - m.zero) / (m.play[1] - m.zero)

    def at_y(x: float) -> float:
        return 800 + 34 * float(np.sin(x / 150))

    xs = np.arange(90, 90 + 1530 * ease(w / 0.55), 6)
    if len(xs) > 1:
        ys = 800 + 34 * np.sin(xs / 150)
        pts = np.stack([xs, ys], 1).round().astype(np.int32)
        cv2.polylines(im, [pts], False, INK, 74, cv2.LINE_AA)
        cv2.polylines(im, [pts], False, shade(us, 0.5, 40), 54, cv2.LINE_AA)
        q = pts[(xs >= at_x(a)) & (xs <= at_x(b))]
        if len(q) > 1:
            light = shade(us, 0.45, 255 * 0.55)
            cv2.polylines(im, [q], False, WHITE, 128, cv2.LINE_AA)
            cv2.polylines(im, [q], False, us, 100, cv2.LINE_AA)
            cv2.polylines(im, [q - (0, 22)], False, light, 12, cv2.LINE_AA)
    for f in s.story.falls:
        x = at_x(f.t)
        if len(xs) and x < xs[-1]:
            blot = sticker(s.splat(55, s.them, 0.18), 0, 3, 6)
            paste(im, blot, x, at_y(x))
            paste(im, words(s.font, "×", 60, stroke=8), x, at_y(x))
    middle = (at_x(a) + at_x(b)) / 2
    run = min(max(middle, 330), 1400)
    grow(
        im,
        s.person("me", 660),
        run,
        at_y(run) + 8,
        back((w - 0.35) / 0.25) if w > 0.35 else 0,
    )
    cx = 570 if middle > 860 else 1290  # 文字は主役の反対側
    time = f"{n // 60}分{n % 60}秒" if n >= 60 else f"{n}秒"
    drop(im, s.label("いちばん長くて", "us", 84, 900), cx, 110, w - 0.55)
    number = fit(words(s.font, time, 300, us, stroke=22, skew=0), 1000)
    drop(im, number, cx, 360, w - 0.65, 2.0)
    text = s.label("やられずに生きのびた！", "key", 92, 960)
    drop(im, text, cx, 585, w - 0.8)
    rise(im, s.mate(330, "wow"), 1775, 1090, w - 0.7)
    s.answer(im, w - 0.95, 960, 1010, 1300)


def draw_huge(im: Image, view: ResultView, w: float) -> None:
    """塗りポイントが街のように巨大になり、主役がその上に立つ。"""
    s, c = view.stage, view.stage.main
    im[:] = s.rays(c, 760, 420)
    ground = shade(c, 0.55)
    cv2.ellipse(
        im, (960, 1250), (1700, 420), 0, 0, 360, ground, -1, cv2.LINE_AA
    )
    for x, y, k in (
        (210, 240, 0.8),
        (1720, 860, 0.9),
        (1500, 130, 0.6),
        (90, 900, 0.7),
    ):
        s.splat_at(im, min(w, 0.6) + 0.2, x, y, k, s.other, 9)
    text = f"{s.story.points}p"
    b = s.once("huge", lambda: fit(block(s.font, text, 560, c, 90), 1800))
    top = 1050 - b.shape[0]
    v = max(0, w - 0.22)
    shake = 14 * float(np.exp(-6 * v) * np.sin(40 * v))
    fall = 900 * (1 - ease(w / 0.22))
    over(im, b, 960 - b.shape[1] / 2, top + fall + shake)
    if w > 0.2:
        fall = 500 * (1 - ease((w - 0.2) / 0.2))
        grow(im, s.person("me", 560), 480, top + 95 - fall, 1)
    for i, medal in enumerate(s.medals()[:3]):
        z = sticker(stretch(medal, 1.5, smooth=True), 0, 6, 12)
        drop(
            im,
            rotate(z, (3, -2, 2)[i]),
            1190 + (-50, 50, -10)[i],
            100 + 122 * i,
            w - 0.45 - 0.12 * i,
        )
    if w > 0.7:
        grow(im, s.mate(420), 1740, top + 215, back((w - 0.7) / 0.25))
    drop(im, s.label(s.tally(), "us", 62, 1100), 720, 1015, w - 0.95)
    if past := view.plan.past_points:
        usual = f"いつもは{np.median(past):.0f}p"
        rows = s.tag(
            (("塗りポイント", 100, "us"), (usual, 66, "key")), 46, 640
        )
        drop(im, rows, 1190, 480, w - 0.6)


def _sea(color: Color, phase: int, top: int, k: float) -> Image:
    x = np.arange(W, dtype=np.float32)
    y = np.mgrid[0:H, 0:W][0].astype(np.float32)
    wave = 24 * np.sin(x / 95 + phase) + 12 * np.sin(x / 37 + 2 * phase)
    d = y - (top + wave)
    deep = (1 - 0.35 * np.clip(d / 420, 0, 1))[..., None]
    c = np.array(color, np.float32) * k * deep
    foam = ((d > 0) & (d < 13))[..., None]
    c = np.where(foam, c * 0.25 + 255 * 0.75, c)
    out = np.dstack([c.clip(0, 255), np.clip(d, 0, 1) * 255])
    return out.astype(np.uint8)


def draw_shark(im: Image, view: ResultView, w: float) -> None:
    """サメライドが1位。サメ映画のポスターで、海からサメが飛び出す。"""
    s, us, them = view.stage, view.stage.us, view.stage.them
    im[:] = (s.rays(them, 560, 560, dots=False) * 0.62).astype(np.uint8)
    moon = shade(them, 0.45, 140)
    cv2.circle(im, (560, 500), 430, moon, -1, cv2.LINE_AA)
    up = back((w - 0.08) / 0.34) if w > 0.08 else 0.0
    roll = 0.0 if w < 0.42 else 1.2 * float(np.sin((w - 0.42) * 5))
    far = s.once("far", lambda: _sea(us, 1, 770, 0.55))
    near = s.once("near", lambda: _sea(us, 3, 900, 0.85))
    drift = 14 * float(np.sin(w * 3))
    over(im, far, drift, 0)
    if up > 0:
        z = rotate(s.pose("shark", us, 930), -16 * (1 - min(up, 1)) + roll)
        y = 1015 - z.shape[0] + 900 * (1 - up)
        over(im, z[:, ::-1], 585 - z.shape[1] / 2, y)
    over(im, near, -drift, 0)
    if w > 0.12:
        for x, y, k in ((230, 900, 0.75), (900, 915, 0.6)):
            s.splat_at(im, w - 0.12, x, y, k, us, 9)
    title = fit(words(s.font, "サメライド", 215, INK, stroke=20), 930)
    drop(im, title, 1430, 250, w - 0.40, 2.0)
    first = words(s.font, "No.1", 330, us, KEY, stroke=26)
    drop(im, first, 1430, 510, w - 0.52, 2.2)
    own = s.story.own_weapon
    rows = [f"主演 {own}"] if own else []
    rows.append(f"{s.story.tally.kill}人たおした（アシスト込み）")
    for i, text in enumerate(rows):
        q = fit(words(s.font, text, 74, INK, stroke=11, skew=0), 880)
        slide(im, q, 1440, 690 + 104 * i, w - 0.66 - 0.08 * i, 0, 500)
    s.answer(im, w - 0.86, 960, 1010, 1500)
