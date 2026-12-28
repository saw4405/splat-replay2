"""動画の見た目の共通部品。見出し・ソマル・インク・映像の切り抜きを、両チームの色を渡して作る

使い方の判断は ../design-system.md。ここに置くのは、毎回同じでよい数値と描き方だけ。
部品はすべて BGRA か BGR の numpy 画像を返す。場面選び・時刻・配置・動きは、動画ごとのスクリプトで決める。
必要なもの: backend/.venv（numpy・OpenCV・Pillow）と、下の SOMARU にあるソマルの原画・書体・飛沫（git 管理外）
"""
from __future__ import annotations

import colorsys
import sys
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

SOMARU = Path(__file__).resolve().parents[4] / "backend/decoration-sources/somaru"
sys.path.insert(0, str(SOMARU / "src"))
import somaru as _somaru  # noqa: E402
from draw import font, over, splat, sticker  # noqa: E402

Color = tuple[int, int, int]  # BGR
Box = tuple[float, float, float, float]  # 左, 上, 右, 下
Row = tuple[str, int, str]  # 文字, 大きさ, 役割（us / them / two / key）

INK: Color = (24, 18, 16)
WHITE: Color = (255, 255, 255)
YELLOW: Color = (60, 235, 255)
TILT = 0.045  # 見出しの右上がり
MARGIN = 90


# ---- 色 ----
def _hsv(c: Color) -> tuple[float, float, float]:
    return colorsys.rgb_to_hsv(c[2] / 255, c[1] / 255, c[0] / 255)


def tidy(c: Color) -> Color:
    """録画から測ったチーム色を、見出しに使える明るさへ整える。色味は変えない"""
    h, s, v = _hsv(c)
    r, g, b = colorsys.hsv_to_rgb(h, s, max(v, 0.84))
    return round(b * 255), round(g * 255), round(r * 255)


def key_color(us: Color, them: Color) -> Color:
    """数字に使う目立つ色。ふだんは黄色。チーム色が黄色に近い試合では、どちらの色とも読まれない白に替える"""
    y = _hsv(YELLOW)[0]
    near = min(min(abs(_hsv(c)[0] - y), 1 - abs(_hsv(c)[0] - y)) for c in (us, them))
    return WHITE if near < 34 / 360 else YELLOW


# ---- ハイライトの形。(枠, 幅, 高さ, 種) → 0〜1 の濃さ ----
def _noise(seed: int, n: int, smooth: float) -> np.ndarray:
    v = cv2.GaussianBlur(np.random.default_rng(seed).normal(size=(n, 1)).astype(np.float32), (1, int(smooth * 6) | 1), smooth)[:, 0]
    return v / (np.abs(v).max() + 1e-6)


def _poly(pts: list[tuple[float, float]], w: int, h: int) -> np.ndarray:
    m = np.zeros((h, w), np.uint8)
    cv2.fillPoly(m, [np.round(np.array(pts) * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    return m.astype(np.float32) / 255


def _brush(q: Box, w: int, h: int, seed: int, dry: float = 0.75) -> np.ndarray:
    x0, y0, x1, y1 = q
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    line, fine, wave = _noise(seed, h, 9), _noise(seed + 1, h, 1.6), _noise(seed + 2, w, 60)
    left, right = x0 + 26 * line + 20 * fine, x1 + 48 * line[::-1] + 34 * fine[::-1]
    m = np.clip(x - left[:, None], 0, 1) * np.clip(right[:, None] - x, 0, 1)
    m *= np.clip(y - (y0 + 9 * wave[None]), 0, 1) * np.clip((y1 + 5 * wave[None]) - y, 0, 1)
    f = np.clip((x - x0) / max(1.0, x1 - x0), 0, 1)
    hair = np.roll(fine, 211 % h)[:, None] + 0.35 * np.sin(x / 170 + line[:, None] * 5)
    return m * (1 - np.clip((hair - (1.12 - 0.80 * dry * f**2.2)) * 7, 0, 1))


def _slant(q: Box, w: int, h: int, seed: int) -> np.ndarray:
    x0, y0, x1, y1 = q
    k = (y1 - y0) * 0.16
    return _poly([(x0 - k, y1), (x0 + k, y0), (x1 + k, y0), (x1 - k, y1)], w, h)


def _tape(q: Box, w: int, h: int, seed: int) -> np.ndarray:
    x0, y0, x1, y1 = q
    r = np.random.default_rng(seed)
    ys = np.linspace(y0, y1, 9)
    a = [(x0 - 14 + 24 * (k % 2) + r.uniform(-5, 5), y) for k, y in enumerate(ys)]
    b = [(x1 + 14 - 24 * (k % 2) + r.uniform(-5, 5), y) for k, y in enumerate(ys)]
    return _poly(a + b[::-1], w, h)


def _ribbon(q: Box, w: int, h: int, seed: int) -> np.ndarray:
    x0, y0, x1, y1 = q
    c, t = (y0 + y1) / 2, (y1 - y0) * 0.24
    return _poly([(x0 - 1.6 * t, y0), (x1 + 1.6 * t, y0), (x1 + 0.4 * t, c), (x1 + 1.6 * t, y1), (x0 - 1.6 * t, y1), (x0 - 0.4 * t, c)], w, h)


def _arrow(q: Box, w: int, h: int, seed: int) -> np.ndarray:
    x0, y0, x1, y1 = q
    c, k, o = (y0 + y1) / 2, (y1 - y0) * 0.40, 24
    return _poly([(x0 - k, c), (x0, y0 - o), (x0, y0), (x1, y0), (x1, y0 - o), (x1 + k, c), (x1, y1 + o), (x1, y1), (x0, y1), (x0, y1 + o)], w, h)


def _under(q: Box, w: int, h: int, seed: int) -> np.ndarray:
    x0, y0, x1, y1 = q
    return _brush((x0, y0 + (y1 - y0) * 0.58, x1, y1 + 12), w, h, seed, 0.45)


SHAPES: dict[str, Callable[..., np.ndarray]] = {"brush": _brush, "slant": _slant, "tape": _tape, "ribbon": _ribbon, "arrow": _arrow, "under": _under}
PARTIAL = {"under"}  # 文字の一部にしか敷かない形。文字はいつも白＋縁にする


# ---- 見出し ----
@lru_cache(64)
def _layers(rows: tuple[Row, ...], shape: str, align: str, seed: int) -> tuple:
    boxes, y, wide = [], float(MARGIN), 0.0
    for s, size, _ in rows:
        x0, t, r, b = font(size).getbbox(s)
        py = max(12.0, size * 0.10)
        boxes.append((r - x0, b - t, x0, t, py))
        wide = max(wide, r - x0 + 2 * size * 0.22)
    w = int(wide + 2 * MARGIN)
    h = int(sum(b[1] + 2 * b[4] + 6 for b in boxes) + 2 * MARGIN)
    text = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d, marks = ImageDraw.Draw(text), []
    for i, ((s, size, role), (tw, th, x0, t, py)) in enumerate(zip(rows, boxes, strict=True)):
        px = size * 0.22
        x = MARGIN + px if align == "left" else (w - tw) / 2 if align == "center" else w - MARGIN - px - tw
        kind = "slant" if shape == "arrow" and role != "two" else shape
        marks.append(SHAPES[kind]((x - px, y, x + tw + px, y + th + 2 * py), w, h, seed + 7 * i))
        p, f = (x - x0, y + py - t), font(size)
        dark = role == "key" and shape not in PARTIAL
        if not dark:
            d.text(p, s, font=f, fill=INK[::-1], stroke_width=max(9, size // 15), stroke_fill=INK[::-1])
        d.text(p, s, font=f, fill=(INK if dark else WHITE)[::-1])
        y += th + 2 * py + 6
    rim = cv2.GaussianBlur(cv2.dilate(np.maximum.reduce(marks), np.ones((11, 11))), (0, 0), 1.5)
    rim = np.maximum(rim, np.roll(rim, (8, 6), (0, 1)))  # 背景が同じ色でも沈まない暗い縁
    return rim[..., None], [m[..., None] for m in marks], np.asarray(text)[..., [2, 1, 0, 3]].astype(np.float32)


def headline(rows: tuple[Row, ...], us: Color, them: Color, shape: str = "brush", share: float = 0.5, sway: float = 0.0, align: str = "center", seed: int = 5) -> np.ndarray:
    """見出しのかたまり（BGRA、余白 MARGIN つき）。

    役割: us=自チームの色 / them=相手の色 / two=2色（左から share が自チーム） / key=数字用の目立つ色
    """
    rim, marks, tx = _layers(rows, shape, align, seed)
    h, w = rim.shape[:2]
    us, them = tidy(us), tidy(them)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    span = w - 2 * MARGIN
    e = MARGIN + span * share + sway - (y - h / 2) * 0.32 + (h if share >= 1 else -h if share <= 0 else 0)
    two = np.where((x < e)[..., None], np.array(us, np.float32), np.array(them, np.float32))
    two = np.where((np.abs(x - e) < 6)[..., None], 255, two)
    role = {"us": np.array(us, np.float32), "them": np.array(them, np.float32), "two": two, "key": np.array(key_color(us, them), np.float32)}
    c, a = np.zeros((h, w, 3), np.float32) + np.array(INK, np.float32), rim
    for m, r in zip(marks, rows, strict=True):
        c, a = c * (1 - m) + role[r[2]] * m, np.maximum(a, m)
    ta = tx[..., 3:] / 255
    out = np.dstack([c * (1 - ta) + tx[..., :3] * ta, np.maximum(a, ta) * 255]).clip(0, 255).astype(np.uint8)
    up = int(TILT * w)
    return cv2.warpAffine(out, np.float32([[1, 0, 0], [-TILT, 1, up]]), (w, h + up), flags=cv2.INTER_LINEAR)


# ---- ソマル ----
MOOD = {"ask": 60.0, "talk": 148.0, "glad": 69.0, "joy": 176.0, "tense": 326.0, "sad": 262.0}  # 原画のコマ。動かすときは somaru.py の act() と同じ区間を使う


def character(mood: str, us: Color, them: Color, fill: float | None = None, flip: bool = False, k: float = 1.0) -> np.ndarray:
    """ソマル（BGRA、縁取りつき）。fill は自チーム色に染まる割合。None はまだ白い（答えが出る前）。k は 1.4 まで（原画より大きくしない）"""
    if not 0 < k <= 1.4:
        raise ValueError("k は 0 より大きく 1.4 以下")
    pale: Color = (238, 236, 232)
    s = _somaru.body(_somaru.cels(MOOD[mood]), -0.2 if fill is None else fill, 0.0, tidy(us), pale if fill is None else tidy(them))[:518]
    f = _somaru.SC / _somaru.K * k
    s = cv2.resize(s, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    return sticker(s[:, ::-1].copy() if flip else s, 0, 7, 14)


# ---- インク・映像・配置 ----
def blot(im: np.ndarray, cx: float, cy: float, k: float, col: Color, age: float = 1.2) -> None:
    """飛び散って画面に残るインク。age は飛んでからの秒数"""
    n = 11 + (min(age, 0.3) / 0.3) ** 0.7 * 44 + max(0.0, min(age, 1.6) - 0.3) * 12
    s = splat(int(n), tidy(col))
    put(im, cv2.resize(s, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR), cx, cy)


def stage(game: np.ndarray, zoom: float = 1920 / 1080, cx: float = 960, top: float = 0, dim: float = 0.0, rest: Color = INK, size: tuple[int, int] = (1080, 1920)) -> np.ndarray:
    """1920×1080 のコマを切り抜いて画面に敷く。dim は文字を読ませる間の暗さ（0〜1）。引いて下が空いたら、rest の色のインクで埋める"""
    w, h = size
    im = cv2.warpAffine(game, np.float32([[zoom, 0, w / 2 - cx * zoom], [0, zoom, top]]), (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    if dim > 0:
        g = cv2.cvtColor(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), cv2.COLOR_GRAY2BGR)
        im = cv2.addWeighted(im, 1 - 0.68 * dim, g, 0.18 * dim, 0)
    end = 1080 * zoom + top
    if end < h:  # 帯に見えないよう、左右ほど高く盛り上げる
        y, x = np.mgrid[0:h, 0:w].astype(np.float32)
        side = np.abs(x / w * 2 - 1) ** 3
        d = y - (end - 14 - 230 * side + 16 * np.sin(x / 61) * side + 7 * np.sin(x / 23))
        a = np.clip(d + 0.5, 0, 1)[..., None]
        c = np.array(tidy(rest) if rest != INK else INK, np.float32) * (0.9 + 0.1 * np.exp(-(((d - 16) / 11) ** 2)))[..., None]
        im = (im * (1 - a) + c * a).clip(0, 255).astype(np.uint8)
    return im


def put(im: np.ndarray, s: np.ndarray, cx: float, cy: float, k: float = 1.0) -> Box:
    """s の中心を (cx, cy) に置く。置いた範囲を返す"""
    if k != 1:
        s = cv2.resize(s, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
    h, w = s.shape[:2]
    over(im, s, cx - w / 2, cy - h / 2)
    return cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2


def on_screen(q: Box, zoom: float = 1920 / 1080, cx: float = 960, top: float = 0, width: int = 1080) -> Box:
    """録画の中の範囲が、画面のどこに映るか。カウントなど、隠してはいけない表示を避けるときに使う"""
    return (q[0] - cx) * zoom + width / 2, q[1] * zoom + top, (q[2] - cx) * zoom + width / 2, q[3] * zoom + top


COUNT: Box = (785, 120, 1140, 260)  # カウント。ヤグラとホコでは進み具合に合わせて左右へ動くので、その場面のコマで確かめる
NOTICE: Box = (510, 240, 1410, 350)  # 「カウントリードした！」などの通知
FEED: Box = (690, 780, 1230, 1050)  # 撃破通知
