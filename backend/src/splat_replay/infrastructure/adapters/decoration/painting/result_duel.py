"""相手の姿を見せるリザルト。因縁対決・果たし状・お得意さま・全員たおした。"""

from __future__ import annotations

import cv2
import numpy as np

from .compositing import Image, back, ease, fit, over, rotate, sticker
from .headline import INK
from .lettering import WHITE, block, column, plain, words
from .result_view import ResultView
from .stage import H, W, drop, paper, paste, rise, shade, solid, tumble


def draw_duel(im: Image, view: ResultView, w: float) -> None:
    """因縁の相手との一騎打ち。登場の問いに、画面全体で答える。"""
    s, r = view.stage, view.stage.rival
    assert r
    us, them = s.us, s.them

    def halves() -> Image:
        y, x = np.mgrid[0:H, 0:W].astype(np.float32)
        e = x - (960 + (540 - y) * 0.42)
        e -= 14 * np.sin(y / 23) + 9 * np.sin(y / 9)
        a = np.clip(e / 2, 0, 1)[..., None]
        out = s.rays(us, 480, 560) * (1 - a) + s.rays(them, 1440, 560) * a
        out[np.abs(e) < 11] = 255
        return out.astype(np.uint8)

    im[:] = s.once("halves", halves)
    k = ease(w / 0.2)
    v = max(0, w - 0.2)
    kick = 22 * float(np.exp(-9 * v) * np.sin(55 * v))
    f, h = s.person("foe", 1000), s.person("me", 1200)
    over(im, f, 1950 - f.shape[1] + (1 - k) * 900 + kick, 130)
    over(im, h, 330 - h.shape[1] / 2 - (1 - k) * 900 - kick, 90)
    most = max(r.won, r.lost)
    for n, cx, color, word, late in (
        (r.won, 780, us, "たおした", 0.0),
        (r.lost, 1195, them, "やられた", 0.15),
    ):
        number = block(s.font, str(n), 400 if n >= most else 310, color, 46)
        drop(im, number, cx, 450, w - 0.35 - late, 2.2)
        text = words(s.font, word, 84, color, stroke=11)
        drop(im, text, cx - 20 * (late > 0), 700, w - 0.45 - late)
    text = f"因縁の{r.weapon}と{r.total}回勝負！"
    role = "us" if r.won >= r.lost else "them"
    drop(im, s.label(text, role, 92, 1250), 960, 110, w - 0.6)
    rise(im, s.mate(340, "wow", flip=False), 950, 1095, w - 0.7, 340)


def draw_revenge(im: Image, view: ResultView, w: float) -> None:
    """因縁の相手に負け越した試合。次に向けた果たし状を、縦書きで見せる。"""
    s, r = view.stage, view.stage.rival
    assert r
    im[:] = s.rays(s.them, 420, 560)
    f = s.person("foe", 1060)
    over(im, f, 380 - f.shape[1] / 2 - 800 * (1 - ease(w / 0.2)), 70)
    o = ease((w - 0.08) / 0.30)  # 折った紙が右から左へ開く
    if o > 0:
        p = solid(1120, 1010, WHITE)
        p[..., :3] = s.once(
            "letter", lambda: paper(9, (214, 234, 242), 1120, 1010)
        )
        for i in range(1, 7):
            fold = p[:, 160 * i - 3 : 160 * i + 3, :3]
            fold[:] = (fold * 0.88).astype(np.uint8)
        vow = shade(s.us, 0.85)
        for text, x, top, tall, late in (
            (column(s.font, "果たし状", 208, INK, 1.10), 868, 48, 920, 0.16),
            (column(s.font, f"因縁の{r.weapon}どの", 82), 730, 60, 900, 0.34),
            (column(s.font, f"{r.won}回たおして", 100), 580, 60, 900, 0.46),
            (column(s.font, f"{r.lost}回やられた", 100), 440, 150, 850, 0.56),
            (column(s.font, "次は負けない！", 146, vow), 236, 40, 930, 0.72),
        ):
            u = w - late
            if u <= 0:
                continue
            k = min(1.0, tall / text.shape[0])
            z = text.copy()
            if k < 1:
                z = cv2.resize(
                    text, None, fx=k, fy=k, interpolation=cv2.INTER_AREA
                ).astype(np.uint8)
            z[round(z.shape[0] * ease(u / 0.22)) :, :, 3] = 0  # 上から書く
            over(p, z, x, top)
        n = max(8, round(1120 * o))
        over(im, sticker(p[:, 1120 - n :].copy(), 0, 5, 14), 1857 - n, 2)
    rise(im, s.pose("fight", s.us, 520), 700, 1095, w - 0.6, 620)


def draw_all(im: Image, view: ResultView, w: float) -> None:
    """相手4人を全員たおした。4枚のカードに、順にインクの判を押す。"""
    s, us = view.stage, view.stage.us
    im[:] = s.rays(s.main, 960, 620)
    named = all(s.story.them)
    for i, slot in enumerate((3, 2, 1, 0)):  # 画面の左から
        u = w - 0.05 * i
        if u <= 0:
            continue
        c = solid(440, 680 if named else 600, WHITE)
        c[20:580, 20:420, :3] = s.suspect(slot)
        if named:  # 1人でも分からなければ、4枚とも名前なしでそろえる
            name = fit(plain(s.font, s.story.them[slot] or "", 50), 404)
            paste(c, name, 220, 630)
        v = w - 0.30 - 0.11 * i
        if v > 0:  # 顔は隠さず、胸の高さに押す
            k = 1 + 0.8 * (1 - ease(v / 0.12))
            paste(c, s.splat(55, us, 0.44 * k), 220, 430)
            c[..., 3] = 255
            stamp = words(s.font, "たおした", 84, us, stroke=10)
            drop(c, rotate(stamp, 8), 220, 430, v)
        framed = cv2.copyMakeBorder(
            c, 6, 6, 6, 6, cv2.BORDER_CONSTANT, value=(*INK, 255)
        ).astype(np.uint8)
        z = rotate(framed, (2.5, -2, 2, -2.5)[i])
        z = cv2.resize(z, None, fx=0.9, fy=0.9, interpolation=cv2.INTER_AREA)
        jolt = 14 * float(np.exp(-18 * v)) if v > 0 else 0.0
        fall = 900 * (1 - back(u / 0.25)) + jolt
        paste(
            im,
            sticker(z.astype(np.uint8), 0, 2, 12),
            222 + 412 * i,
            (590 if s.rival else 640) + fall,
        )
    text = s.label("相手4人を全員たおした！", "us", 128, 1500)
    drop(im, text, 960, 118, w - 0.72, 1.8)
    mate = s.pose("stamp", us, 420) if s.won else s.mate(360)
    rise(im, mate, 1768, 1090, w - 0.35, 520)
    s.answer(im, w - 0.85, 760, 1010, 1400)


def draw_regular(im: Image, view: ResultView, w: float) -> None:
    """同じ相手を4回以上たおした。スタンプカードに回数だけ判が並ぶ。"""
    s, us = view.stage, view.stage.us
    assert view.plan.regular
    slot, n = view.plan.regular
    im[:] = s.rays(s.main, 960, 620)
    rows = 1 if n <= 5 else 2
    r = 112 if rows == 1 else 100
    spots = [
        (612 + 228 * (i % 5), 510 if rows == 1 else 366 + 262 * (i // 5))
        for i in range(5 * rows)
    ]

    def card() -> Image:
        c = solid(1720, 850, WHITE)
        c[..., :3] = paper(21, (226, 240, 246), 1720, 850)
        cv2.rectangle(c, (0, 0), (1720, 178), (*us, 255), -1)
        title = words(s.font, "お得意さまカード", 128, INK, stroke=13, skew=0)
        over(c, title, 50, 89 - title.shape[0] / 2)
        c[216:736, 44:460, :3] = cv2.resize(
            s.suspect(slot)[:500], (416, 520), interpolation=cv2.INTER_CUBIC
        )
        cv2.rectangle(c, (44, 216), (460, 736), (*INK, 255), 7)
        name = s.story.them[slot]
        text = f"{name} さま" if name else "お得意さま"
        paste(c, fit(plain(s.font, text, 58), 416), 252, 792)
        for i, at in enumerate(spots):
            cv2.circle(c, at, r, (*WHITE, 255), -1, cv2.LINE_AA)
            cv2.circle(c, at, r, (150, 160, 165, 255), 6, cv2.LINE_AA)
            paste(c, plain(s.font, str(i + 1), 90, (188, 196, 200)), *at)
        if rows == 1:
            q = plain(s.font, "たおすたびに1つ", 56, (110, 120, 126))
            over(c, q, 1068 - q.shape[1] / 2, 262)
        return c

    c = s.once("card", card).copy()
    step = min(0.10, 0.44 / n)
    for i, (x, y) in enumerate(spots[:n]):
        v = w - 0.28 - step * i
        if v <= 0:
            break
        k = (1 + 0.9 * (1 - ease(v / 0.11))) * r / 112
        paste(c, s.splat(55, us, 0.29 * k), x, y)
        stamp = words(s.font, "たおした", 50, us, stroke=8)
        drop(c, rotate(stamp, (9, -7, 6, -9, 8)[i % 5]), x, y, v)
    c[..., 3] = 255
    framed = cv2.copyMakeBorder(
        c, 7, 7, 7, 7, cv2.BORDER_CONSTANT, value=(*INK, 255)
    ).astype(np.uint8)
    y = 600 + 1000 * (1 - back(w / 0.25))
    tumble(im, sticker(framed, 0, 2, 14), -2, 0.88, W / 2 - 40, y)
    text = s.label(f"同じ相手を{n}回たおした！", "us", 128, 1500)
    drop(im, text, 960, 100, w - 0.76, 1.8)
    mate = s.pose("stamp", us, 430) if s.won else s.mate(370)
    rise(im, mate, 1765, 1090, w - 0.3, 520)
    s.answer(im, w - 0.86, 760, 1022, 1400)
