"""見せ場の映像を使うリザルト。ハイライトと、延長の一撃。"""

from __future__ import annotations

import cv2
import numpy as np

from splat_replay.domain.services.match_result import Panel

from .compositing import Image, ease, over, rotate
from .headline import INK, Row
from .lettering import words
from .result_view import PRE, ResultView
from .stage import H, W, drop, rise

_Point = tuple[float, float]
_Quad = tuple[_Point, _Point, _Point, _Point]


def _burst(w: int, h: int, seed: int) -> Image:
    """集中線。真ん中は空ける。"""
    rng = np.random.default_rng(seed)
    a = np.zeros((h, w), np.uint8)
    far = np.hypot(w, h)
    for turn in np.sort(rng.uniform(0, 2 * np.pi, 95)):
        s, e = rng.uniform(0.80, 1.05), rng.uniform(0.004, 0.016)
        tip = (
            w / 2 + np.cos(turn) * w / 2 * s,
            h / 2 + np.sin(turn) * h / 2 * s,
        )
        ends = [
            (w / 2 + np.cos(turn + q) * far, h / 2 + np.sin(turn + q) * far)
            for q in (-e, e)
        ]
        pts = np.array([tip, *ends]).round().astype(np.int32)
        cv2.fillPoly(a, [pts], (255,), cv2.LINE_AA)
    return np.dstack([np.full((h, w, 3), 255, np.uint8), a]).astype(np.uint8)


def _boxes(panels: tuple[Panel, ...]) -> list[_Quad]:
    """いちばんの見せ場を大きく。起きた順に左から（縦は上から）。"""
    top, bottom, left, right, gap = 20.0, 1060.0, 20.0, 1900.0, 11.0
    big = next(i for i, p in enumerate(panels) if p.main)

    def tall(a: float | None, b: float | None) -> _Quad:
        return (
            (left if a is None else a + 45 + gap, top),
            (right if b is None else b + 45 - gap, top),
            (right if b is None else b - 45 - gap, bottom),
            (left if a is None else a - 45 + gap, bottom),
        )

    def half(q: _Quad, *, up: bool) -> _Quad:
        y = (top + bottom) / 2
        a, b = (q[0][0] + q[3][0]) / 2, (q[1][0] + q[2][0]) / 2
        if up:
            return q[0], q[1], (b, y - gap), (a, y - gap)
        return (a, y + gap), (b, y + gap), q[2], q[3]

    if len(panels) == 2:
        c = 1140 if big == 0 else 780
        return [tall(None, c), tall(c, None)]
    if big == 0:
        side = tall(1180, None)
        return [tall(None, 1180), half(side, up=True), half(side, up=False)]
    if big == 2:
        side = tall(None, 740)
        return [half(side, up=True), half(side, up=False), tall(740, None)]
    return [tall(None, 520), tall(520, 1400), tall(1400, None)]


def _cell(im: Image, picture: Image, quad: _Quad, shift: float) -> None:
    """斜めの枠に絵をはめる。"""
    p = np.array(quad, np.float32)
    (x0, y0), (x1, y1) = p.min(0), p.max(0)
    h, w = picture.shape[:2]
    k = max((x1 - x0) / w, (y1 - y0) / h)
    m = np.array(
        [
            [k, 0, (x0 + x1) / 2 - w * k / 2],
            [0, k, (y0 + y1) / 2 - h * k / 2 + shift],
        ],
        np.float32,
    )
    z = cv2.warpAffine(
        picture,
        m,
        (W, H),
        flags=cv2.INTER_AREA,
        borderMode=cv2.BORDER_REPLICATE,
    )
    edge = (p + (0, shift)).round().astype(np.int32)
    a = np.zeros((H, W), np.uint8)
    cv2.fillPoly(a, [edge], (255,), cv2.LINE_AA)
    over(im, np.dstack([z, a]).astype(np.uint8), 0, 0)
    cv2.polylines(im, [edge], True, INK, 9, cv2.LINE_AA)


def _panel_picture(view: ResultView, i: int, quad: _Quad, u: float) -> Image:
    """コマの今の絵。山を越えたら止めて、集中線で強調する。"""
    p, peak = view.plan.panels[i], view.plan.peaks[i]
    low = 862 if p.count < 3 else 800  # 通知は3つ以上重なると上へ伸びる
    reel = view.reel(peak + (0.55 if p.wipe else 0.02), low)
    f = reel[min(len(reel) - 1, max(0, int(u * 60)))]
    x0, x1 = min(q[0] for q in quad), max(q[0] for q in quad)
    aspect = (x1 - x0) / (quad[2][1] - quad[0][1])
    cw = min(W, round(594 * aspect))
    ch = min(594, round(cw / aspect))
    top = round((594 - ch) * 0.45)
    left = 960 - cw // 2
    z = f[top : top + ch, left : left + cw].copy()
    if u <= 0:
        return (z * 0.55).astype(np.uint8)
    stop = u - PRE
    if stop > 0:
        h, w = z.shape[:2]
        lines = view.stage.once(("burst", w, h, i), lambda: _burst(w, h, i))
        over(z, lines, 0, 0, min(1, stop / 0.06) * 0.92)
        if stop < 0.09:
            k = stop / 0.09 * 0.6
            white = np.full_like(z, 255)
            z = cv2.addWeighted(z, 0.4 + k, white, 0.6 - k, 0)
    return z.astype(np.uint8)


def draw_highlight(im: Image, view: ResultView, w: float) -> None:
    """自分の見せ場を、動く漫画のコマで見せる。1つずつ動き、山で止まる。"""
    s, panels = view.stage, view.plan.panels
    im[:] = 248
    quads = _boxes(panels)
    for i, q in enumerate(quads):
        come = w + 0.06 - 0.05 * i  # コマは先に全部並べる
        if come > 0:
            picture = _panel_picture(view, i, q, w - 0.26 * i)
            _cell(im, picture, q, -900 * (1 - ease(come / 0.12)))
    for i, (p, q) in enumerate(zip(panels, quads, strict=True)):
        u = w - 0.26 * i - PRE + 0.05
        if u <= 0:
            continue
        x0, x1, y1 = q[3][0], q[2][0], q[2][1]
        rows: tuple[Row, ...] = ((p.text, 100, "us"),)
        if p.sub:
            rows += ((p.sub, 62, "key"),)
        last = x1 > 1800 and y1 > 1000  # 右下のコマはソマルの席を空ける
        room = round((x1 - x0) * (0.86 if p.main else 0.92)) - 220 * last
        t = s.tag(rows, 118 if p.main else 78, room)
        cx = max((x0 + x1) / 2 - 130 * last, x0 + t.shape[1] / 2 + 6)
        lift = 104 if y1 > 1000 and s.rival else 26
        drop(im, t, cx, y1 - lift - t.shape[0] / 2, u, 1.9, 0.12)
        if p.main and "全滅" not in p.text + (p.sub or ""):
            bang = rotate(words(s.font, "ドパッ！", 150, s.us, stroke=15), 9)
            notice = any(-0.3 < p.t - n.t < 2.6 for n in s.match.notices)
            x = q[0][0] + (q[1][0] - q[0][0]) * 0.30 + 60
            drop(im, bang, x, 450 if notice else 290, u - 0.05, 2.2, 0.12)
    e = w - 0.26 * (len(panels) - 1) - PRE
    rise(im, s.mate(330), 1772, 1085, (e - 0.02) * 25 / 22)
    s.answer(im, e - 0.05, 640, 1010, 1180, 58)


def draw_overtime(im: Image, view: ResultView, w: float) -> None:
    """延長戦でたおした瞬間を画面いっぱいに見せ、山で止める。"""
    s = view.stage
    assert view.plan.extra
    times, end = view.plan.extra
    t = times[-1]
    reel = view.reel(t + 0.02, 862)
    u = w - 0.10
    f = reel[min(len(reel) - 1, max(0, int(u * 60)))][:, 432:1488]
    stop = u - PRE
    k = 1.0 + 0.05 * ease(max(0, u) / 0.5)
    if stop > 0:
        k += 0.10 * float(np.exp(-9 * stop)) + 0.02 * stop
    m = np.array(
        [
            [W / 1056 * k, 0, W / 2 - W / 2 * k],
            [0, H / 594 * k, H / 2 - H / 2 * k],
        ],
        np.float32,
    )
    im[:] = cv2.warpAffine(
        f,
        m,
        (W, H),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
    if stop > 0:
        lines = s.once("burst", lambda: _burst(W, H, 7))
        over(im, lines, 0, 0, min(1, stop / 0.06) * 0.95)
        if stop < 0.09:
            v, white = stop / 0.15, np.full_like(im, 255)
            im[:] = cv2.addWeighted(im, 0.4 + v, white, 0.6 - v, 0)
    drop(im, s.label("延長戦！", "key", 150, 700), 370, 130, w - 0.05, 1.8)
    n = max(1, round(end - t))
    ago = s.once(
        "ago", lambda: words(s.font, f"終了{n}秒前", 250, s.us, stroke=24)
    )
    if ago.shape[1] > 1330:
        k = 1330 / ago.shape[1]
        ago = cv2.resize(
            ago, None, fx=k, fy=k, interpolation=cv2.INTER_AREA
        ).astype(np.uint8)
    drop(im, ago, 700, 640, stop, 2.2)
    head = "延長だけで" if len(times) > 1 else ""
    text = f"{head}{len(times)}人たおした！"
    drop(im, s.label(text, "us", 130, 1200), 700, 868, stop - 0.14)
    rise(im, s.mate(460), 1650, 1090, stop - 0.2, 560)
    s.answer(im, stop - 0.28, 660, 1015, 1200)
