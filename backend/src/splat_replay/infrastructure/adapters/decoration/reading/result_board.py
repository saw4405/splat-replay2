"""個人リザルトの板から、塗りポイントと表彰を読む。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path

import cv2
import numpy as np

from splat_replay.domain.models.match_story import Medal

from ..gate import Gate
from ..media import FULL, HEIGHT, WIDTH, read_frames
from .death_cause import SPECIALS
from .matching import Array, Image, corr
from .ocr import distance, plain, read_line

_RANKED = (
    "バトル トドメ数 アシスト数 塗りポイント カウント進行 ガチエリア塗り "
    "ガチエリア前線キープ ガチヤグラ関与時間 ガチホコ運搬距離 "
    "ガチアサリブロック ガチアサリ運搬距離 ガチアサリゴール インク消費量 "
    "移動距離 注目された時間 耐えたダメージ 味方のジャンプ先 自陣塗り 敵陣塗り"
).split()
_PLAIN = ("ベストカウント更新", "ファーストスプラット")  # 順位のつかない表彰
_SPOTS = ((985, 492), (1163, 561), (1342, 631))
_TAIL_SECONDS = 15.0


def _is_board(f: Image) -> bool:
    return bool(
        f[262:318, 1190:1310].max() < 70
        and (f[270:312, 1320:1450].min(2) > 200).mean() > 0.08
        and (f[455:520, 1000:1300].min(2) > 200).mean() > 0.3
    )


def read_board(path: Path, duration: float, gate: Gate) -> Image | None:
    """板が出そろっている最後のコマ。"""
    found = None
    for f in read_frames(
        path, fps=5, start=duration - _TAIL_SECONDS, gate=gate
    ):
        if _is_board(f):
            found = f
    return found


def board_time(path: Path, duration: float, gate: Gate) -> float | None:
    """板が出そろう時刻。"""
    start = max(0.0, duration - 5)
    rows = [
        cv2.resize(f, (96, 54), interpolation=cv2.INTER_AREA).astype(float)
        for f in read_frames(path, fps=30, start=start, box=FULL, gate=gate)
    ]
    for i, z in enumerate(rows):
        panel = z[35:37, 44:87]
        dark = abs(panel.mean() - 26) < 8 and panel.std() < 6
        if dark and z[3:8, 60:90].std() > 12:
            return start + i / 30
    return None


def _fit(g: Array) -> Array:
    x = np.asarray(g)
    ys, xs = np.where(x > 140)
    body = x[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    return cv2.resize(
        body.astype(np.float32), (20, 34), interpolation=cv2.INTER_AREA
    )


def read_points(f: Image, digits: Sequence[Array]) -> int | None:
    """塗りポイント。時計と同じ書体なので、時計の数字の見本と比べる。"""
    g = f[262:318, 1300:1452].min(2)
    n, _, st, _ = cv2.connectedComponentsWithStats((g > 140).astype(np.uint8))
    boxes = sorted(
        (int(x), int(y), int(w), int(h))
        for x, y, w, h, s in st[1:n]
        if h > 24 and s > 60
    )
    if len(boxes) < 2:
        return None
    samples = [_fit(d) for d in digits]
    out = ""
    for x, y, w, h in boxes[:-1]:  # いちばん右の塊は「p」
        if w <= 12:  # 細い塊は 1 だけ
            out += "1"
            continue
        glyph = _fit(g[y : y + h, x : x + w])
        s = sorted(
            ((corr(glyph, r), k) for k, r in enumerate(samples) if k != 1),
            reverse=True,
        )
        if s[0][0] < 0.7 or s[0][0] - s[1][0] < 0.03:
            return None
        out += str(s[0][1])
    return int(out)


def read_medals(f: Image) -> tuple[Medal, ...]:
    return tuple(_medal(f, x, y) for x, y in _SPOTS)


def _medal(f: Image, x: int, y: int) -> Medal:
    area = f[y - 60 : y + 60, x - 20 : x + 350]
    m = cv2.getRotationMatrix2D((185, 60), -4.0, 1)
    level = cv2.warpAffine(area, m, (370, 120), borderValue=(255, 255, 255))
    g = level[38:82, 24:342].max(2)
    icon = f[y - 25 : y + 25, x - 65 : x - 12].reshape(-1, 3).astype(int)
    gold = bool(((icon[:, 2] - icon[:, 0]) > 90).mean() > 0.3)
    texts = [
        plain(
            read_line(
                cv2.resize(
                    g, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC
                ).astype(np.uint8)
            )
        )
        for k in (1.0, 1.5, 2.0)
    ]
    # 「No.」に続く数字は読み違えやすいので、名前だけを比べる
    names = [re.sub(r"N.{0,4}$", "", q) for q in texts]
    if not any(texts):
        return Medal(None, gold)
    s = sorted(
        (
            min(
                distance(q, plain(w)) / max(len(q), len(plain(w)), 1)
                for q in (texts if w in _PLAIN else names)
            ),
            w,
        )
        for w in (*_RANKED, *SPECIALS, *_PLAIN)
    )
    if s[0][0] >= 0.6 or s[1][0] - s[0][0] <= 0.03:
        return Medal(None, gold)
    name = s[0][1]
    if name in _PLAIN:
        return Medal(name, gold)
    rank = _rank(g.astype(np.uint8))
    return Medal(f"{name} No.{rank}" if rank else None, gold)


def _rank(g: Image) -> int | None:
    """右端の塊の幅で 1 と 2 を分ける。"""
    n, _, st, _ = cv2.connectedComponentsWithStats((g < 130).astype(np.uint8))
    glyphs = [
        (int(q[0]), int(q[2])) for q in st[1:n] if q[3] >= 19 and q[4] > 60
    ]
    return (1 if max(glyphs)[1] <= 11 else 2) if glyphs else None


def spawn_time(path: Path, hud_at: float, gate: Gate) -> float | None:
    """登場シーンから試合の表示に替わる時刻。

    時計の読み始めは試合で遅れることがあるので、ルール画面の白が明ける時刻
    （表示の6.8秒前）から決める。白が見えなければ None。
    """
    start = max(0.0, hud_at - 14)
    white = [
        i
        for i, f in enumerate(
            read_frames(
                path,
                fps=30,
                start=start,
                seconds=hud_at - start + 0.5,
                gate=gate,
            )
        )
        if cv2.resize(
            f, (WIDTH // 20, HEIGHT // 20), interpolation=cv2.INTER_AREA
        ).min()
        > 235
    ]
    if not white:
        return None
    at = start + white[-1] / 30 + 6.8
    return at if -8 < at - hud_at < 1 else None
