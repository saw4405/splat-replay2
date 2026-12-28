"""刷り物に見立てたリザルト。手配書・号外・雑誌の表紙・レシート・トレカ。"""

from __future__ import annotations

import cv2
import numpy as np

from .compositing import (
    Color,
    Floats,
    Image,
    back,
    ease,
    fit,
    over,
    rotate,
    sticker,
)
from .headline import INK
from .lettering import KEY, WHITE, column, plain, words
from .result_view import ResultView
from .stage import (
    H,
    Stage,
    W,
    drop,
    grow,
    noise,
    paper,
    paste,
    rays,
    rise,
    shade,
    slide,
    solid,
    stretch,
    tumble,
)

_GRAY: Color = (90, 90, 90)


def _poster(s: Stage) -> Image:
    """縁の欠けた、古い紙の手配書。"""
    im = s.rays(s.main, 960, 540).astype(np.float32)
    rng = np.random.default_rng(3)
    n = cv2.resize(noise(rng, (34, 60)), (W, H), interpolation=cv2.INTER_CUBIC)
    g = noise(rng, (H, W))
    fine = cv2.resize(noise(rng, (120, 210)), (W, H))
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    e = np.minimum(np.minimum(x - 40, 1880 - x), np.minimum(y - 26, 1054 - y))
    e = e + 9 * n + 5 * fine
    k = 1 + 0.035 * n + 0.012 * g - 0.30 * np.exp(-np.clip(e, 0, None) / 60)
    sheet = np.array((176, 214, 236), np.float32) * k[..., None]
    a: Floats = np.clip(e / 2, 0, 1).astype(np.float32)
    shadow = cv2.GaussianBlur(np.roll(a, (14, 10), (0, 1)), (0, 0), 12)
    im = im * (1 - shadow[..., None] * 0.6)
    im = im * (1 - a[..., None]) + sheet * a[..., None]
    out = im.clip(0, 255).astype(np.uint8)
    cv2.rectangle(out, (92, 84), (792, 996), INK, -1)
    out[98:982, 106:778] = rays(s.us, 960, 620)[98:982, 624:1296]
    return out


def draw_wanted(im: Image, view: ResultView, w: float) -> None:
    """手配書。塗りポイントがそのまま懸賞金になる。"""
    s = view.stage
    im[:] = s.once("poster", lambda: _poster(s))
    grow(im, s.person("me", 900), 442, 1060, back(w / 0.25))
    drop(im, plain(s.font, "WANTED", 178), 1345, 160, w - 0.10)
    if w > 0.25:
        over(im, plain(s.font, "懸賞金", 66), 860, 272)
        over(im, plain(s.font, "塗りポイント", 44), 1090, 286)
        n = round((s.story.points or 0) * ease((w - 0.25) / 0.45))
        z = fit(words(s.font, f"{n}p", 260, s.us, stroke=14, skew=0), 960)
        if w > 0.70:
            z = stretch(z, 1 + 0.10 * float(np.exp(-(w - 0.70) * 9)))
        paste(im, z, 1335, 484)
    if w > 0.55:
        over(im, plain(s.font, "罪状", 66), 860, 622)
    for i, medal in enumerate(s.medals()[:3]):
        z = sticker(stretch(medal, 1.3, smooth=True), 0, 4, 8)
        x, y = 1320 + (-10, 40, 10)[i], 700 + 90 * i
        drop(im, rotate(z, (3, -2, 2)[i]), x, y, w - 0.6 - 0.1 * i)
    if w > 0.95:
        drop(im, s.label(s.tally(), "us", 64, 1060), 1330, 985, w - 0.95)
    rise(im, s.mate(330), 1768, 940, w - 0.75, 500)


def _press(view: ResultView) -> Image:
    """ソマル新聞の1面。"""
    s, best = view.stage, view.plan.best
    assert best
    unit, what, top = {
        "kill": ("人", "たおした", "最多"),
        "special": ("回", "スペシャル発動", "最多"),
        "death": ("回", "やられたのは", "最少"),
    }[best.kind]
    p = paper(5, (222, 230, 234), W, H)
    cv2.rectangle(p, (28, 26), (W - 28, H - 26), INK, 5)
    cv2.rectangle(p, (1630, 52), (1866, 700), INK, -1)
    over(p, column(s.font, "ソマル新聞", 118, WHITE, 1.02), 1682, 72)
    cv2.rectangle(p, (52, 52), (1604, 250), INK, -1)
    text = f"ここ{best.matches}試合で{top}！"
    paste(p, fit(plain(s.font, text, 150, WHITE), 1490), 828, 151)
    # 写真は、色を抜いた網点の地に、本人だけ色つき
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    gray = rays((205, 205, 205), 420, 640, dots=False).astype(np.float32)
    dots = np.hypot((x + y) % 14 - 7, (x - y) % 14 - 7) < 3.4
    photo = np.where(dots[..., None], gray * 0.66, gray).astype(np.uint8)
    h = s.person("me", 900)
    over(photo, h, 406 - h.shape[1] / 2, 300)
    p[276:960, 52:760] = photo[276:960, 52:760]
    cv2.rectangle(p, (52, 276), (760, 960), INK, 6)
    over(p, plain(s.font, what, 92), 810, 290)
    number = f"{best.value}{unit}"
    b = fit(words(s.font, number, 380, s.us, stroke=20, skew=0), 800)
    paste(p, b, 1205, 585)
    if best.kind == "kill":
        over(p, plain(s.font, "（アシスト込み）", 44), 1240, 330)
    for i in range(5):  # 本文は読ませない。線だけの記事
        for left, right in ((810, 1180), (1210, 1590)):
            q = 818 + 30 * i
            end = right - (110 if i == 4 else 0)
            cv2.line(p, (left, q), (end, q), (150, 155, 158), 11)
    cv2.line(p, (785, 790), (1604, 790), INK, 4, cv2.LINE_AA)
    out = solid(W, H, WHITE)
    out[..., :3] = p
    return out


def draw_news(im: Image, view: ResultView, w: float) -> None:
    """最多・最少を更新した試合。くるくる回って飛んでくる号外。"""
    s = view.stage
    im[:] = s.rays(s.main, 960, 540)
    a = ease(w / 0.38)
    page = s.once("press", lambda: _press(view))
    tumble(im, page, -2.2 + 540 * (1 - a), 0.06 + 0.90 * a, W / 2, H / 2)
    extra = rotate(words(s.font, "号外！", 150, s.us, stroke=16), 10)
    drop(im, extra, 1660, 800, w - 0.45, 2.4)
    mate = s.pose("news", s.us, 370) if s.won else s.mate(340)
    rise(im, mate, 1335, 1090, w - 0.55, 520)
    s.answer(im, w - 0.7, 640, 1010, 1160)


def _cover(s: Stage) -> Image:
    """表紙の地と題字。"""
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    c = np.array(s.main, np.float32)
    k = np.clip(1 - np.hypot(x - 900, y - 480) / 1150, 0, 1)[..., None]
    p = c * 0.72 * (1 - k) + (c * 0.35 + 165) * k
    p = p.clip(0, 255).astype(np.uint8)
    q = cv2.resize(
        plain(s.font, "月刊ソマル", 372, WHITE),
        (1840, 330),
        interpolation=cv2.INTER_AREA,
    ).astype(np.uint8)
    shadow = np.zeros_like(q)
    shadow[..., 3] = cv2.GaussianBlur(q[..., 3], (0, 0), 9) // 2
    over(p, shadow, 48, 38)
    over(p, q, 40, 28)
    return p


def _barcode(s: Stage) -> Image:
    """号数と棒線。"""
    b = solid(250, 130, WHITE)
    x, (month, day) = 14, s.story.day
    for v in np.random.default_rng(month * 100 + day).integers(3, 9, 24):
        if x + v < 236:
            b[10:76, x : x + int(v) // 2 + 1, :3] = INK
        x += int(v) + 2
    paste(b, fit(plain(s.font, f"{s.day()}号", 44), 230), 125, 102)
    return b


def draw_cover(im: Image, view: ResultView, w: float) -> None:
    """注目された時間が1位。フラッシュを浴びて雑誌の表紙になる。"""
    s, us = view.stage, view.stage.us
    im[:] = s.once("cover", lambda: _cover(s))
    h = s.person("me", 1500)
    y = 105 + 60 * (1 - ease(w / 0.4))
    over(im, h, 930 - h.shape[1] / 2, y)
    text = s.label("注目された時間", "us", 104, 760)
    slide(im, text, 420, 420, w - 0.34, -900)
    first = words(s.font, "No.1", 270, us, KEY, stroke=22)
    drop(im, first, 380, 670, w - 0.44, 2.2)
    rows = [
        (f"{s.story.tally.kill}人たおした", 92, 362),
        ("（アシスト込み）", 50, 470),
    ]
    if s.story.points is not None:
        rows.append((f"塗り {s.story.points}p", 92, 532))
    for i, (row, size, top) in enumerate(rows):
        stroke = 9 if size < 90 else 12
        q = words(s.font, row, size, INK, stroke=stroke, skew=0)
        slide(im, fit(q, 600), 1580, top, w - 0.55 - 0.07 * i, 900)
    over(
        im, s.once("barcode", lambda: _barcode(s)), 44, 800 if s.rival else 910
    )
    mate = s.pose("camera", us, 385) if s.won else s.mate(360)
    rise(im, mate, 1690, 1090, w - 0.2, 620)
    for a in (0.30, 0.44, 0.72):  # フラッシュ
        v = w - a
        if 0 <= v < 0.10:
            k = 0.55 * (1 - v / 0.10)
            white = np.full_like(im, 255)
            im[:] = cv2.addWeighted(im, 1 - k, white, k, 0)
    s.answer(im, w - 0.85, 660, 1015, 1200)


def _receipt(s: Stage) -> Image:
    p = solid(800, 1000, (250, 252, 252))
    over(p, plain(s.font, "レシート", 96), 48, 40)
    day = plain(s.font, s.day(), 64, _GRAY)
    over(p, day, 752 - day.shape[1], 62)
    tally = s.story.tally
    items = [
        ("たおした", f"{tally.kill}人"),
        ("やられた", f"{tally.death}回"),
        ("スペシャル", f"{tally.special}回"),
    ]
    if s.story.points is not None:
        items.append(("塗り", f"{s.story.points}p"))
    y = 172
    for x in range(48, 752, 34):
        cv2.line(p, (x, y), (x + 18, y), (*INK, 255), 6)
    y += 30
    for name, value in items:
        q = plain(s.font, name, 74)
        over(p, q, 48, y + 46 - q.shape[0] / 2)
        if name == "たおした":
            note = plain(s.font, "アシスト込み", 26, _GRAY)
            over(p, note, 56 + q.shape[1], y + 48)
        q = plain(s.font, value, 90)
        over(p, q, 752 - q.shape[1], y + 46 - q.shape[0] / 2)
        y += 112
    for x in range(48, 752, 34):
        cv2.line(p, (x, y + 6), (x + 18, y + 6), (*INK, 255), 6)
    for x in range(0, 800, 40):  # 切り取りのぎざぎざ
        cut = np.array([(x, 1000), (x + 20, 974), (x + 40, 1000)], np.int32)
        cv2.fillPoly(p, [cut], (0, 0, 0, 0))
    return p


def draw_receipt(im: Image, view: ResultView, w: float) -> None:
    """インク消費量が1位。ソマル商店のレシートで試合を精算する。"""
    s, us, top = view.stage, view.stage.us, 730
    im[:] = s.rays(s.main, 480, 520)
    clerk = s.pose("clerk", us, 640) if s.won else s.mate(640)
    up = 700 * (1 - (back((w - 0.05) / 0.25) if w > 0.05 else 0))
    dark = shade(us, 0.40)
    if not s.won:
        grow(im, clerk, 470, top + 190 + up, 1)
    cv2.rectangle(im, (0, top), (W, H), dark, -1)
    cv2.rectangle(im, (0, top), (W, top + 30), shade(us, 0.8, 30), -1)
    cv2.line(im, (0, top), (W, top), INK, 8)
    if s.won:  # 手だけがカウンターの手前に掛かる
        grow(im, clerk, 470, top + 82 + up, 1)
        if up > 0:
            cv2.rectangle(im, (0, top + 90), (W, H), dark, -1)
    q = words(s.font, "ソマル商店", 150, us, stroke=16, skew=0)
    over(im, q, 470 - q.shape[1] / 2, 785 if s.rival else 840)
    # 下のレジから、上へ印字されながら出てくる
    n = round(1000 * ease((w - 0.10) / 0.45))
    if n > 8:
        slip = s.once("receipt", lambda: _receipt(s))[:n].copy()
        z = rotate(sticker(slip, 0, 4, 12), 1.5)
        over(im, z, 1390 - z.shape[1] / 2, 1022 - n)
    text = s.tag(
        (("インク消費量", 74, "us"), ("No.1！", 130, "key")), 118, 800
    )
    drop(im, rotate(text, 6), 1400, 850, w - 0.68, 2.4)
    s.answer(im, w - 0.85, 482, 1016, 930)


def _trading_card(s: Stage) -> Image:
    c = solid(720, 1000, KEY)
    y, x = np.mgrid[0:1000, 0:720].astype(np.float32)
    hue = ((x + y * 0.6) / 6 % 180).astype(np.uint8)
    foil = np.dstack([hue, np.full_like(hue, 90), np.full_like(hue, 255)])
    c[..., :3] = cv2.cvtColor(foil, cv2.COLOR_HSV2BGR)
    cv2.rectangle(c, (26, 26), (694, 974), (*INK, 255), -1)
    name = s.story.own_weapon or "主役"
    q = words(s.font, name, 84, s.us, stroke=10, skew=0)
    paste(c, fit(q, 640), 360, 92)
    photo = s.rays(s.main, 960, 560)[120:920, 640:1280].copy()
    h = s.person("me", 1010)
    over(photo, h, 320 - h.shape[1] / 2, 30)
    c[160:960, 40:680, :3] = photo
    q = plain(s.font, s.day(), 56, WHITE)
    cv2.rectangle(c, (650 - q.shape[1], 880), (680, 960), (*INK, 255), -1)
    over(c, q, 664 - q.shape[1], 920 - q.shape[0] / 2)
    mask = np.zeros((1000, 720), np.uint8)
    cv2.rectangle(mask, (30, 0), (690, 1000), (255,), -1)
    cv2.rectangle(mask, (0, 30), (720, 970), (255,), -1)
    for at in ((30, 30), (690, 30), (30, 970), (690, 970)):
        cv2.circle(mask, at, 30, (255,), -1, cv2.LINE_AA)
    c[..., 3] = mask
    return c


def _spinning(s: Stage, w: float) -> Image:
    """くるくる回って表で止まり、斜めに照り返すカード。"""
    c = s.once("card", lambda: _trading_card(s)).copy()
    a = ((w - 0.45) / 0.5) % 2.2
    if w > 0.45 and a < 1:
        y, x = np.mgrid[0:1000, 0:720].astype(np.float32)
        d = np.abs(x + y * 0.5 - (-150 + 1500 * a)) / 90
        k = np.clip(1 - d, 0, 1)[..., None] * 0.6
        c[..., :3] = (c[..., :3] * (1 - k) + 255 * k).astype(np.uint8)
    turn = float(np.cos(2 * np.pi * 1.5 * (1 - ease(w / 0.45))))
    if turn < 0:
        c[..., :3] = s.us
        q = words(s.font, "ソマル", 170, INK, stroke=16, skew=0)
        paste(c, q, 360, 500)
    wide = max(4, round(720 * abs(turn)))
    return cv2.resize(c, (wide, 1000), interpolation=cv2.INTER_AREA).astype(
        np.uint8
    )


def draw_card(im: Image, view: ResultView, w: float) -> None:
    """試合が1枚のカードになる。数は、最近の最多を満タンにした棒で見せる。"""
    s, us, them = view.stage, view.stage.us, view.stage.them
    im[:] = (s.rays(s.main, 470, 540) * 0.45).astype(np.uint8)
    tumble(im, sticker(_spinning(s, w), 0, 3, 14), 3, 0.98, 440, 535)
    tally, most = s.story.tally, view.plan.recent
    points = s.story.points
    rows = (
        ("たおした", "人", us, tally.kill, most.kill if most else 0),
        ("やられた", "回", them, tally.death, most.death if most else 0),
        ("スペシャル", "回", us, tally.special, most.special if most else 0),
        ("塗り", "p", us, points, max(view.plan.past_points, default=0)),
    )
    for i, (name, unit, color, value, top) in enumerate(rows):
        u = w - 0.36 - 0.09 * i
        if u <= 0:
            continue
        y = 40 + 208 * i if s.rival else 62 + 218 * i
        q = words(s.font, name, 82, INK, stroke=11, skew=0)
        slide(im, q, 880 + q.shape[1] / 2, y, u, 900)
        if i == 0:
            note = words(s.font, "アシスト込み", 34, INK, stroke=7, skew=0)
            slide(im, note, 985 + q.shape[1], y + 48, u, 900)
        text = "−" if value is None else f"{value}{unit}"
        q = words(s.font, text, 128, color, stroke=14, skew=0)
        slide(im, q, 1870 - q.shape[1] / 2, y - 22, u, 900)
        cv2.rectangle(im, (888, y + 128), (1862, y + 172), INK, -1)
        full = max(top, value or 0, 1)
        n = round(962 * (value or 0) / full * ease((u - 0.08) / 0.3))
        if n > 0:
            light = shade(color, 0.5, 127)
            end = 894 + n
            cv2.rectangle(im, (894, y + 134), (end, y + 166), color, -1)
            cv2.rectangle(im, (894, y + 134), (end, y + 143), light, -1)
    if w > 0.8 and most:
        text = "棒の右端＝最近の試合の最多"
        z = words(s.font, text, 40, INK, stroke=8, skew=0)
        over(im, z, 1375 - z.shape[1] / 2, 874 if s.rival else 940)
    rise(im, s.mate(330), 130, 1090, w - 0.6)
    s.answer(im, w - 0.86, 1150, 1015, 1450)
