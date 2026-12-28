"""「のこりカウント」とペナルティの札を読む。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

import cv2
import numpy as np

from .matching import Array, Image, brightest, corr, crop, darkest

COUNT_BAND = (500, 185, 1480, 265)  # ヤグラとホコで、札が動く帯
_FIXED = {"us": (800, 150, 900, 212), "them": (1020, 150, 1126, 212)}
_PENALTY = {"us": (818, 220, 928, 264), "them": (994, 220, 1104, 264)}
_SURE = 0.86
_Part = tuple[int, int, int, int]
SIDES = ("us", "them")


def _normalize(m: Image) -> Array:
    return cv2.resize(m, (20, 34), interpolation=cv2.INTER_AREA).astype(
        np.float32
    )


def _parts(
    g: Image, th: float, high: tuple[int, int], wide: tuple[int, int]
) -> list[_Part]:
    n, _, st, _ = cv2.connectedComponentsWithStats(
        (g > th).astype(np.uint8), connectivity=4
    )
    return sorted(
        (int(x), int(y), int(w), int(h))
        for x, y, w, h, s in st[1:n]
        if high[0] <= h <= high[1]
        and wide[0] <= w <= wide[1]
        and s > 0.25 * w * h
    )


def _digits(
    g: Image, parts: Sequence[_Part], digits: Sequence[Array]
) -> tuple[int | None, float]:
    if not parts or len(parts) > 3:
        return None, 0.0
    best = [
        max(
            (corr(_normalize(g[y : y + h, x : x + w]), t), k)
            for k, t in enumerate(digits)
        )
        for x, y, w, h in parts
    ]
    return int("".join(str(b[1]) for b in best)), min(b[0] for b in best)


def _fixed_count(
    f: Image, side: str, digits: Sequence[Array]
) -> tuple[int | None, float]:
    """黒い札（数字がチーム色）と、進行中の札（数字が白）の両方を読む。"""
    x0, _, x1, _ = _FIXED[side]
    c = crop(f, _FIXED[side])
    out: tuple[int | None, float] = (None, 0.0)
    for g in (brightest(c), darkest(c)):
        lo, hi = np.percentile(g, 35), np.percentile(g, 98)
        if hi - lo < 60:
            continue
        for k in (0.5, 0.62):
            ps = _parts(g, float(lo + (hi - lo) * k), (33, 47), (9, 32))
            if ps and max(p[1] for p in ps) - min(p[1] for p in ps) > 8:
                continue
            cx = [x + w / 2 for x, _, w, _ in ps]
            # 幅の狭い 1 も含め、中心は等間隔に並ぶ
            if any(not 21 <= b - a <= 32 for a, b in zip(cx, cx[1:])):
                continue
            # 数字は札の中央に並ぶ。隠れて一部だけ見えた数は捨てる
            mid = (cx[0] + cx[-1]) / 2 if ps else 0
            if abs(mid - (x1 - x0) / 2) > 9:
                continue
            v, q = _digits(g, ps, digits)
            if (
                v is not None
                and v <= 100
                and (len(ps) < 3 or v == 100)
                and q > out[1]
            ):
                out = v, q
    return out


def read_penalty(
    f: Image, side: str, templates: Mapping[str, Array]
) -> int | None:
    """「+30」。先頭の + の形が確かめられたときだけ値を返す。"""
    digits = [templates[f"d{d}"] for d in range(10)]
    x0, _, x1, _ = _PENALTY[side]
    g = darkest(crop(f, _PENALTY[side]))
    # 減っている間は札が点滅して薄くなるので、明るさは相対で見る
    lo, hi = float(np.percentile(g, 40)), float(np.percentile(g, 98.5))
    if hi - lo < 35:
        return None
    best: tuple[int | None, float] = (None, 0.0)
    for th in (150, 185, lo + (hi - lo) * 0.5, lo + (hi - lo) * 0.68):
        ps = _parts(g, th, (13, 34), (6, 24))
        for i, (x, y, w, h) in enumerate(ps):
            if not _is_plus(g, th, (x, y, w, h)):
                continue
            ds = [
                p for p in ps[i + 1 :] if 23 <= p[3] <= 34 and p[0] - x < 70
            ][:2]
            if not ds or ds[0][0] - x - w > 12:
                continue
            # 全体は札の中央。片方の数字が隠れた読みは捨てる
            mid = (x + ds[-1][0] + ds[-1][2]) / 2
            if abs(mid - (x1 - x0) / 2) > 9:
                continue
            v, q = _digits(g, ds, digits)
            if v is not None and q > best[1]:
                best = v, q
    return best[0] if best[1] > 0.8 else None


def _is_plus(g: Image, th: float, part: _Part) -> bool:
    x, y, w, h = part
    if not (13 <= w <= 22 and 13 <= h <= 22 and abs(w - h) <= 4):
        return False
    m = g[y : y + h, x : x + w] > th
    q = max(1, w // 4)
    return bool(
        m[:q, :q].mean() <= 0.35
        and m[-q:, -q:].mean() <= 0.35
        and m[h // 2, :].mean() >= 0.8
        and m[:, w // 2].mean() >= 0.8
    )


def _glyphs(strip: Image) -> list[tuple[int, Array]]:
    """「のこり」の下の帯から数字の塊を取り出す（左から順）。"""
    n, _, st, _ = cv2.connectedComponentsWithStats(
        (strip > 140).astype(np.uint8)
    )
    out: list[tuple[int, Array]] = []
    for x, y, w, h, s in st[1:n]:
        if 28 <= h <= 38 and 8 <= w <= 26 and s > 150 and 5 <= y <= 13:
            part = cv2.resize(strip[y : y + h, x : x + w], (20, 34))
            out.append((int(x), part.astype(np.float32)))
    return sorted(out, key=lambda g: g[0])


def _anchors(m: Image, tpl: Array) -> list[int]:
    """「のこり」の文字がある横位置。"""
    v = cv2.matchTemplate(m[:45], np.asarray(tpl), cv2.TM_CCOEFF_NORMED).max(0)
    out: list[int] = []
    while v.max() > 0.54:
        x = int(v.argmax())
        out.append(x)
        v[max(0, x - 18) : x + 18] = 0
    return sorted(out)


def _badge_side(f: Image, x: int, tw: int, ink: Array) -> str:
    """数字の両脇の地色で、どちらのチームのカウントかを決める。"""
    left, top = COUNT_BAND[:2]
    c = f[top + 28 : top + 72, left + x + 1 : left + x + tw - 1]
    px = c.reshape(-1, 3).astype(np.float32)
    px = px[(px.max(1) - px.min(1)) > 70]  # 数字の白と縁の黒を除く
    if not len(px):
        return "them"
    us, them = np.asarray(ink, np.float32)
    nearer = np.abs(px - us).sum(1) - np.abs(px - them).sum(1)
    return "us" if np.median(nearer) < 0 else "them"


def read_counts(
    f: Image, rule: str, templates: Mapping[str, Array], ink: Array
) -> list[tuple[str, int, int]]:
    """見えている (側, のこりカウント, 帯の中の横位置)。"""
    if rule in ("area", "asari"):
        out = []
        for side in SIDES:
            digits = [templates[f"{side}{d}"] for d in range(10)]
            v, q = _fixed_count(f, side, digits)
            if v is not None and q > _SURE:
                out.append((side, v, 0))
        return out
    if rule not in ("yagura", "hoko"):
        return []
    out = []
    m = darkest(crop(f, COUNT_BAND))
    tw = templates["noko"].shape[1]
    for x in _anchors(m, templates["noko"]):
        g = _glyphs(m[28:78, max(0, x - 6) : x + tw + 8])
        # 残り1桁は中央に1文字だけ出る。重なって隠れた2桁とは位置で見分ける
        single = len(g) == 1 and abs(g[0][0] + 8 - (min(x, 6) + tw / 2)) < 7
        if len(g) != 2 and not single:
            continue
        best = [
            max((corr(gg, templates[f"d{d}"]), d) for d in range(10))
            for _, gg in g
        ]
        if min(b[0] for b in best) > _SURE:
            value = int("".join(str(b[1]) for b in best))
            out.append((_badge_side(f, x, tw, ink), value, x))
    return out
