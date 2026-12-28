"""複数の試合をまとめた動画のサムネイル（1280×720）。

右下の幅320×高さ115は、再生時間が重なるので文字を置かない。
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import cv2
import numpy as np
from PIL import Image as PILImage
from PIL import ImageDraw, ImageFont

from splat_replay.domain.services.session_thumbnail import Design, Session

from ..assets import DecorationAssets
from ..materials import Materials
from .compositing import (
    Color,
    Floats,
    Image,
    over,
    rotate,
    sticker,
)
from .headline import tidy
from .ink import InkArt
from .poses import draw_pose
from .sprite_key import cut_out
from .stage import stretch

W, H = 1280, 720
_MAX_BYTES = 1_900_000
_INK: Color = (24, 18, 16)
_WHITE: Color = (255, 255, 255)
_YELLOW: Color = (0, 230, 255)
_PALE: Color = (224, 210, 201)
_CRAYON_FONTS = ("/System/Library/Fonts/ヒラギノ丸ゴ ProN W4.ttc",)


def _rgb(code: int) -> Color:
    return code & 255, code >> 8 & 255, code >> 16


_COLORS = tuple(
    _rgb(c)
    for c in (
        0x7A3CFF,
        0xFF7A1A,
        0x12B8D8,
        0xFFD21A,
        0xEA41D3,
        0xFF5A14,
        0x2F55FF,
        0x9BE01A,
        0xFF2F6D,
        0x16C784,
        0xFFA800,
        0xB22CFF,
        0x1A9BFF,
        0xE8E020,
        0xFF4FA3,
        0x22D3A6,
    )
)
# ガラスをなめる絵の、緑の背景と見分けにくい体の内側（1536×864 の座標）
_GLASS_BODY = (
    (
        (250, 330),
        (252, 285),
        (275, 235),
        (310, 205),
        (390, 185),
        (480, 215),
        (540, 300),
        (530, 420),
        (440, 470),
        (330, 485),
        (270, 430),
    ),
    (
        (742, 110),
        (770, 50),
        (840, 28),
        (930, 60),
        (990, 130),
        (985, 170),
        (900, 215),
        (800, 225),
        (750, 180),
    ),
    (
        (1012, 160),
        (1060, 105),
        (1200, 75),
        (1300, 120),
        (1333, 200),
        (1300, 290),
        (1235, 352),
        (1180, 425),
        (1115, 485),
        (1092, 540),
        (1040, 635),
        (930, 715),
        (850, 770),
        (840, 850),
        (480, 850),
        (440, 700),
        (530, 560),
        (640, 420),
        (690, 370),
        (760, 325),
        (850, 300),
        (930, 262),
    ),
)


class CannotDraw(RuntimeError):
    """素材が足りず、この案を作れない。"""


@dataclass(frozen=True)
class ThumbnailContent:
    session: Session
    match_name: str
    rule_name: str
    match_icon: Path | None
    rule_icon: Path | None
    materials: tuple[Materials | None, ...]  # 試合ごと


class _Random:
    """同じ回なら同じ並びになる乱数。"""

    def __init__(self) -> None:
        self._seed = 7

    def __call__(self) -> float:
        self._seed = self._seed * 16807 % 2147483647
        return self._seed / 2147483647


def _load(path: Path, mode: int = cv2.IMREAD_UNCHANGED) -> Image:
    # Windows の OpenCV は日本語のパスを開けない
    im = cv2.imdecode(np.fromfile(path, np.uint8), mode)
    if im is None:
        raise CannotDraw(f"画像を読めません: {path.name}")
    return im.astype(np.uint8)


def _solid(alpha: Floats, color: Color) -> Image:
    out = np.zeros((*alpha.shape, 4), np.uint8)
    out[..., :3] = color
    out[..., 3] = (alpha.clip(0, 1) * 255).astype(np.uint8)
    return out


def _opaque(im: Image) -> Image:
    full = np.full((*im.shape[:2], 1), 255, np.uint8)
    return np.concatenate([im[..., :3], full], 2)


def _mirror(s: Image) -> Image:
    return s[:, ::-1].copy()


def _fill(im: Image, w: int, h: int) -> Image:
    """w×h に満たす大きさにし、はみ出しは中央を残して切る。"""
    k = max(w / im.shape[1], h / im.shape[0])
    size = (math.ceil(im.shape[1] * k), math.ceil(im.shape[0] * k))
    way = cv2.INTER_AREA if k < 1 else cv2.INTER_CUBIC
    z = cv2.resize(im, size, interpolation=way).astype(np.uint8)
    x, y = (z.shape[1] - w) // 2, (z.shape[0] - h) // 2
    return z[y : y + h, x : x + w].copy()


def _vivid(im: Image, amount: float, contrast: float = 1.0) -> Image:
    """彩度とコントラストを変える。amount が 0 なら灰色。"""
    x = im[..., :3].astype(np.float32)
    gray = 0.072 * x[..., :1] + 0.715 * x[..., 1:2] + 0.213 * x[..., 2:]
    x = (gray + (x - gray) * amount - 127.5) * contrast + 127.5
    out = im.copy()
    out[..., :3] = x.clip(0, 255).astype(np.uint8)
    return out


def _dim(im: Image, k: float) -> Image:
    out = im.copy()
    out[..., :3] = (out[..., :3] * k).astype(np.uint8)
    return out


def _shadow(
    im: Image, s: Image, x: float, y: float, dy: int, soft: float, k: float
) -> None:
    """影を付けて置く。"""
    p = int(soft * 3)
    a = cv2.copyMakeBorder(
        s[..., 3], p, p, p, p, cv2.BORDER_CONSTANT, value=(0,)
    )
    dark = cv2.GaussianBlur(a.astype(np.float32) / 255, (0, 0), soft) * k
    over(im, _solid(dark.astype(np.float32), (0, 0, 0)), x - p, y - p + dy)
    over(im, s, x, y)


def _disc(size: int, color: Color) -> Image:
    big = np.zeros((size * 4, size * 4), np.uint8)
    cv2.circle(big, (size * 2, size * 2), size * 2 - 1, (255,), -1)
    a = cv2.resize(big, (size, size), interpolation=cv2.INTER_AREA)
    return _solid(a.astype(np.float32) / 255, color)


def _curve(points: list[tuple[float, float]]) -> Floats:
    """点を横になめらかにつなぎ、最後だけ少し下がって切れる線。"""
    out: list[Floats] = []
    u = np.linspace(0, 1, 60, dtype=np.float32)[:, None]
    for a, b in zip(points, points[1:]):
        k = (b[0] - a[0]) * 0.42
        p = np.array([a, (a[0] + k, a[1]), (b[0] - k, b[1]), b], np.float32)
        out.append(
            (1 - u) ** 3 * p[0]
            + 3 * (1 - u) ** 2 * u * p[1]
            + 3 * (1 - u) * u**2 * p[2]
            + u**3 * p[3]
        )
    x, y = points[-1]
    q = np.array([(x, y), (x + 40, y), (x + 74, y + 22)], np.float32)
    out.append((1 - u) ** 2 * q[0] + 2 * (1 - u) * u * q[1] + u**2 * q[2])
    return np.concatenate(out).astype(np.float32)


class ThumbnailPainter:
    def __init__(
        self, assets: DecorationAssets, content: ThumbnailContent
    ) -> None:
        self.assets = assets
        self.content = content
        self.session = content.session
        self.ink = InkArt(assets)
        self._random = _Random()
        self._have = [m for m in content.materials if m is not None]
        # 色を読めた試合が無ければ、ソマルの桃色と黄緑
        first = self._have[0] if self._have else None
        self.us = tidy(first.us) if first else (211, 65, 234)
        self.them = tidy(first.them) if first else (26, 224, 155)
        self._draw: dict[Design, Callable[[Image], None]] = {
            "eye": self._eye,
            "glass": self._glass,
            "gift": self._gift,
            "coaster": self._coaster,
            "crayon": self._crayon,
            "board": self._board,
            "mosaic": self._mosaic,
            "broken": self._broken,
            "crowd": self._crowd,
            "faces": self._faces,
        }
        self.stages: list[Image] = []  # 描いた順の途中の絵（画面に見せる用）
        self._canvas: Image | None = None

    def draw(self, design: Design) -> Image:
        """素材が足りなければ CannotDraw。"""
        im = np.zeros((H, W, 3), np.uint8)
        self.stages, self._canvas = [], im
        self._draw[design](im)
        self._snap(im)
        return im

    def _snap(self, im: Image) -> None:
        """何かを重ねる前の絵を控える。下書き用の別の絵は控えない。"""
        if im is not self._canvas or not im.any():
            return
        size = (W // 2, H // 2)
        small = cv2.resize(im, size, interpolation=cv2.INTER_AREA)
        if not self.stages or not np.array_equal(small, self.stages[-1]):
            self.stages.append(small.astype(np.uint8))

    # ---- 素材 ----
    @cached_property
    def _best_scenes(self) -> list[Path]:
        """勝った試合・キルの多い試合から順に、場面を3つ。"""
        rows = [
            (not m.won, -(m.kill or 0), i, q.scenes)
            for i, (m, q) in enumerate(
                zip(self.session.matches, self.content.materials, strict=True)
            )
            if q
        ]
        rows.sort(key=lambda r: r[:3])
        out = [
            scenes[i]
            for i in range(3)
            for *_, scenes in rows
            if i < len(scenes)
        ]
        return out[:3]

    @cached_property
    def _tiles(self) -> list[Path]:
        """試合を偏らせずに並べた場面。"""
        most = max((len(m.scenes) for m in self._have), default=0)
        out = [
            m.scenes[i]
            for i in range(most)
            for m in self._have
            if i < len(m.scenes)
        ]
        return out[:48]

    def _scene(self, i: int) -> Image:
        if not self._best_scenes:
            raise CannotDraw("使える場面がありません")
        return _load(self._best_scenes[i % len(self._best_scenes)])

    @cached_property
    def _heroes(self) -> list[Image]:
        paths = [m.hero for m in self._have if m.hero][:6]
        if not paths:
            raise CannotDraw("自分の姿を切り抜けていません")
        out: list[Image] = []
        for p in paths:
            s = _load(p)
            s = stretch(s, 1400 / s.shape[0], smooth=True)
            out.append(sticker(s, 8, 8, 16))
        return out

    # ---- 部品 ----
    def _text(
        self,
        im: Image,
        text: str,
        x: float,
        y: float,
        size: float,
        *,
        color: Color = _WHITE,
        edge: Color = _INK,
        stroke: float | None = None,
        turn: float = 0,
    ) -> None:
        """(x, y) を中心に置く文字。turn は時計回りの度数。"""
        self._snap(im)
        font = self.assets.font(round(size))
        s = self._letters(
            font, text, color, edge, size * 0.16 if stroke is None else stroke
        )
        if turn:
            s = rotate(s, -turn)
        over(im, s, x - s.shape[1] / 2, y - s.shape[0] / 2)

    @staticmethod
    def _letters(
        font: ImageFont.FreeTypeFont,
        text: str,
        color: Color,
        edge: Color,
        stroke: float,
    ) -> Image:
        width = round(stroke / 2)
        up, down = font.getmetrics()
        wide = font.getlength(text)
        w = round(wide + 2 * width + 40)
        h = round(up + down + 2 * width + 20)
        q = PILImage.new("RGBA", (w, h), (*edge[::-1], 0))
        d = ImageDraw.Draw(q)
        at = ((w - wide) / 2, h / 2 + (up - down) / 2)
        if width:
            dark = (*edge[::-1], 255)
            d.text(
                at,
                text,
                font=font,
                fill=dark,
                anchor="ls",
                stroke_width=width,
                stroke_fill=dark,
            )
        d.text(at, text, font=font, fill=(*color[::-1], 255), anchor="ls")
        return np.asarray(q)[..., [2, 1, 0, 3]].copy()

    def _picture(
        self,
        im: Image,
        s: Image,
        x: float,
        y: float,
        wide: float,
        turn: float = 0,
    ) -> None:
        """幅 wide にして、中心を (x, y) に置く。"""
        self._snap(im)
        z = stretch(s, wide / s.shape[1])
        if turn:
            z = rotate(z, -turn)
        over(im, z, x - z.shape[1] / 2, y - z.shape[0] / 2)

    def _icon(
        self,
        im: Image,
        path: Path | None,
        x: float,
        y: float,
        w: float,
        r: float,
    ) -> None:
        if path is None:
            return
        s = _load(path)
        if s.ndim < 3 or s.shape[2] < 4:
            return
        ys, xs = np.where(s[..., 3] > 60)
        s = s[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
        self._picture(im, s, x, y, w, r)

    def _match(
        self, im: Image, x: float, y: float, w: float, turn: float = 0
    ) -> None:
        self._icon(im, self.content.match_icon, x, y, w, turn)

    def _rule(
        self, im: Image, x: float, y: float, w: float, turn: float = 0
    ) -> None:
        self._icon(im, self.content.rule_icon, x, y, w, turn)

    def _ball(
        self, im: Image, scene: Image, x: float, y: float, w: int, c: Color
    ) -> None:
        """場面の入った玉。"""
        self._snap(im)
        s = _opaque(_fill(scene, w, w))
        yy, xx = np.mgrid[0:w, 0:w].astype(np.float32) / w - 0.5
        d = np.hypot(xx, yy)
        s[..., :3] = (
            s[..., :3]
            * (1 - 0.47 * np.clip((d - 0.33) / 0.17, 0, 1))[..., None]
        ).astype(np.uint8)
        rim = np.clip((d - 0.45) * w, 0, 1)[..., None]
        s[..., :3] = (s[..., :3] * (1 - rim) + np.array(c) * rim).astype(
            np.uint8
        )
        shine = np.hypot(xx + 0.18, yy + 0.28)
        k = (0.8 * np.clip((0.09 - shine) / 0.04, 0, 1))[..., None]
        s[..., :3] = (s[..., :3] * (1 - k) + 255 * k).astype(np.uint8)
        s[..., 3] = _disc(w, c)[..., 3]
        _shadow(im, s, x - w / 2, y - w / 2, 10, 7, 0.27)

    def _backdrop(self, im: Image, name: str) -> None:
        im[:] = _fill(self.assets.image(name), W, H)

    # ---- 案 ----
    def _eye(self, im: Image) -> None:
        s = _vivid(_fill(self._scene(0), 760, 428), 1.25, 1.08)[
            22:406, 188:572
        ]
        y, x = np.mgrid[0:384, 0:384].astype(np.float32) - 191.5
        dark = np.clip((np.hypot(x, y) - 130) / 62, 0, 1)[..., None]
        s = (s * (1 - 0.8 * dark)).astype(np.uint8)
        ball = _opaque(s)
        ball[..., 3] = _disc(384, _INK)[..., 3]
        over(im, ball, 446, 65)
        self._snap(im)
        rgb, alpha, _ = cut_out(self.assets.image("thumb_eye"))
        front = np.dstack([rgb, alpha]).astype(np.uint8)
        over(im, _fill(front, W, H), 0, 0)
        self._match(im, 108, 112, 190)
        self._rule(im, 1165, 112, 190, -10)
        n = len(self.session.matches)
        text = f"{self.content.rule_name} {n}試合"
        self._text(im, text, 500, 536, 74, stroke=16)
        self._text(im, "まばたき禁止", 490, 640, 146, stroke=28, color=_YELLOW)

    def _glass(self, im: Image) -> None:
        def seen(path: Path) -> float:
            """ソマルと舌で隠れない右下に、どれだけ物が写っているか。"""
            part = cv2.resize(_load(path), (1536, 864))[360:780, 1080:]
            gray = cv2.cvtColor(part, cv2.COLOR_BGR2GRAY)
            return float(cv2.Laplacian(gray, cv2.CV_32F).std())

        paths = [p for m in self._have for p in m.scenes[:8]]
        if not paths:
            raise CannotDraw("使える場面がありません")
        scene = _fill(_load(max(paths, key=seen)), 1536, 864)
        im[:] = cv2.resize(
            _behind_glass(self.assets.image("thumb_glass"), scene),
            (W, H),
            interpolation=cv2.INTER_AREA,
        )
        if xps := [v for _, v in self.session.xps]:
            self._text(im, f"XP{max(xps)}", 560, 634, 146, turn=-3, stroke=30)
        self._match(im, 105, 92, 170, -6)
        self._rule(im, 98, 245, 140, 8)

    def _gift(self, im: Image) -> None:
        self._backdrop(im, "thumb_gift")
        for i, (x, y, w, c) in enumerate(
            (
                (905, 330, 250, _COLORS[1]),
                (1150, 392, 165, _COLORS[7]),
                (505, 250, 190, _COLORS[3]),
            )
        ):
            self._ball(im, self._scene(i), x, y, w, c)
        self._match(im, 690, 130, 230, -8)
        self._rule(im, 1185, 250, 165, 14)
        s = self.session
        won, lost = s.streak(True).length, s.streak(False).length
        text = f"{won}連勝"
        self._text(im, text, 985, 95, 150, turn=5, color=_YELLOW, stroke=28)
        if lost > 1:
            text = f"{lost}連敗"
            self._text(
                im, text, 1080, 527, 100, turn=-4, color=_PALE, stroke=22
            )
        text = f"{len(s.matches)}試合"
        self._text(im, text, 681, 583, 112, turn=-3, stroke=24)

    def _coaster(self, im: Image) -> None:
        """高さは読めたXPだけ。最後に読めた所から先のレールは無い。"""
        y = np.mgrid[0:H, 0:W][0].astype(np.float32) / H
        stops = np.array(
            [(0, 138, 255), (119, 61, 255), (255, 27, 106)], float
        )
        for c in range(3):
            im[..., c] = np.interp(y, (0, 0.6, 1), stops[:, c])
        light = np.zeros((H, W), np.uint8)
        for i in range(24):
            a = i * 0.2618
            pts = [(640.0, 330.0)] + [
                (640 + 1500 * math.cos(q), 330 + 1500 * math.sin(q))
                for q in (a, a + 0.13)
            ]
            cv2.fillPoly(light, [np.array(pts, np.int32)], (255,), cv2.LINE_AA)
        over(im, _solid(light.astype(np.float32) / 255 * 0.13, _WHITE), 0, 0)
        xps = self.session.xps
        if len(xps) < 2:
            raise CannotDraw("XPが足りません")
        values = [v for _, v in xps]
        hi, lo = max(values), min(values)
        n = len(self.session.matches)
        spots = [
            (i * 1472 / n - 32, 205 + (hi - v) / (hi - lo) * 330)
            for i, v in xps
        ]
        points = [(-60.0, spots[0][1]), *spots]
        path = _curve(points)
        purple: Color = (74, 10, 42)

        def at(x: float) -> float:
            return float(np.interp(x, path[:, 0], path[:, 1]))

        for x in range(30, round(min(1250, points[-1][0] + 40)), 78):
            cv2.line(im, (x, round(at(x))), (x, H), purple, 10, cv2.LINE_AA)
        line = path.round().astype(np.int32)
        cv2.polylines(im, [line], False, purple, 50, cv2.LINE_AA)
        cv2.polylines(im, [line], False, _YELLOW, 34, cv2.LINE_AA)
        steps = np.hypot(*np.diff(path, axis=0).T)
        run = np.concatenate([[0], np.cumsum(steps)])
        for d in np.arange(0, run[-1] - 8, 32):  # 枕木
            a, b = (
                np.array([np.interp(q, run, path[:, k]) for k in (0, 1)])
                for q in (d, d + 8)
            )
            along = (b - a) / max(1e-3, float(np.hypot(*(b - a))))
            side = np.array([-along[1], along[0]]) * 17
            quad = np.array([a - side, a + side, b + side, b - side])
            cv2.fillPoly(
                im, [quad.round().astype(np.int32)], purple, cv2.LINE_AA
            )
        cv2.polylines(im, [line], False, _WHITE, 8, cv2.LINE_AA)
        # 車は、いちばん大きく下る所に乗せる
        j = max(
            range(1, len(points)),
            key=lambda i: points[i][1] - points[i - 1][1],
        )
        cx = min(1040, max(240, (points[j][0] + points[j - 1][0]) / 2))
        rgb, alpha, _ = cut_out(self.assets.image("thumb_coaster"))
        car = np.dstack([rgb, alpha]).astype(np.uint8)
        self._picture(im, car, cx, at(cx) - 110, 500, 19)
        top = next(p for p, v in zip(spots, values, strict=True) if v == hi)
        low = next(p for p, v in zip(spots, values, strict=True) if v == lo)
        x = min(1060, max(360, top[0]))
        self._text(im, str(hi), x, 96, 120, turn=-4, stroke=24)
        self._text(
            im,
            str(lo),
            min(800, max(690, low[0])),
            645,
            116,
            turn=-3,
            stroke=28,
            color=(255, 232, 95),
            edge=purple,
        )
        self._text(
            im, "XP乱高下", 290, 630, 98, turn=-4, stroke=26, color=_YELLOW
        )
        self._match(im, 105, 110, 180)
        self._rule(im, 1175, 330, 160, -10)

    def _crayon(self, im: Image) -> None:
        path = next((p for p in _CRAYON_FONTS if Path(p).exists()), None)
        if path is None:
            raise CannotDraw("クレヨンの字に使う書体がありません")
        self._backdrop(im, "thumb_crayon")
        s = self.session
        for i, (text, x, y, size, color, turn) in enumerate(
            (
                (f"{len(s.matches)}しあい", 335, 130, 140, 0xE6007E, -6),
                (f"{s.wins}かち", 300, 345, 170, 0xFF5A00, 4),
                (f"{s.losses}まけ", 320, 520, 165, 0x2456FF, -5),
                (_kana(self.content.match_name), 300, 660, 84, 0x111111, 2),
            )
        ):
            font = ImageFont.truetype(path, size)
            c = _rgb(color)
            q = self._letters(font, text, c, c, size * 0.14)
            q = _crayon_marks(rotate(q, -turn), i)
            self._snap(im)
            over(im, q, x - q.shape[1] / 2, y - q.shape[0] / 2)

    def _board(self, im: Image) -> None:
        """捜査ボード。写真は1枚＝1試合の場面。"""
        n = len(self.session.matches)
        photos = [
            m.scenes[0] if m and m.scenes else None
            for m in self.content.materials
        ]
        if n > 16 or not all(photos):
            raise CannotDraw("場面を抜けていない試合があります")
        y, x = np.mgrid[0:H, 0:W].astype(np.float32)
        d = np.clip(np.hypot((x - 640) / 905, (y - 360) / 509), 0, 1)[
            ..., None
        ]
        im[:] = (
            np.array((94, 154, 207)) * (1 - d) + np.array((51, 98, 143)) * d
        )
        seats = (
            (110, 95),
            (320, 85),
            (535, 100),
            (750, 85),
            (960, 100),
            (1170, 90),
            (105, 290),
            (1175, 285),
            (110, 470),
            (1170, 470),
            (110, 640),
            (320, 630),
            (535, 645),
            (750, 630),
            (960, 640),
            (1170, 645),
        )
        ring = (0, 1, 2, 3, 4, 5, 7, 9, 15, 14, 13, 12, 11, 10, 8, 6)
        used = [seats[j] for j in sorted(ring[i * 16 // n] for i in range(n))]
        few = n <= 8
        k = 1.35 if few else 1.0
        lost = [m.won is False for m in self.session.matches]
        red: Color = (16, 0, 224)
        for (cx, cy), photo, bad in zip(used, photos, lost, strict=True):
            assert photo
            card = np.full((144, 196, 4), 255, np.uint8)
            shot = _fill(_load(photo), 180, 112)
            card[8:120, 8:188, :3] = _vivid(shot, 0) if bad else shot
            card = stretch(card, k)
            card = rotate(card, -(self._random() * 14 - 7))
            w, h = 196 * k / 2 + 8, 144 * k / 2 + 8
            px, py = min(max(cx, w), W - w), min(max(cy, h), H - h)
            _shadow(
                im,
                card,
                px - card.shape[1] / 2,
                py - card.shape[0] / 2,
                8,
                7,
                0.5,
            )
        marks = [p for p, bad in zip(used, lost, strict=True) if bad]
        for a, b in marks:
            cv2.line(im, (a, b - 45), (640, 355), (40, 40, 60), 9, cv2.LINE_AA)
            cv2.line(im, (a, b - 50), (640, 350), red, 9, cv2.LINE_AA)
        for a, b in marks:
            cv2.circle(im, (a, b - 50), 15, _WHITE, -1, cv2.LINE_AA)
            cv2.circle(im, (a, b - 50), 12, red, -1, cv2.LINE_AA)
        for a, b in marks:
            low = 540 if few and a > 960 and b > 600 else b + 8
            self._text(
                im,
                "敗",
                a,
                low,
                110,
                color=red,
                edge=_WHITE,
                stroke=14,
                turn=-12,
            )
        note = np.zeros((320, 810, 4), np.uint8)
        note[:] = (216, 249, 255, 255)
        note = rotate(note, 2)
        _shadow(
            im,
            note,
            640 - note.shape[1] / 2,
            365 - note.shape[0] / 2,
            16,
            15,
            0.6,
        )
        text = f"なぜ{self.session.losses}回も"
        self._text(im, text, 640, 285, 120, turn=-2, color=_INK, stroke=0)
        self._text(
            im, "負けたのか", 640, 430, 152, turn=-2, color=red, stroke=0
        )
        self._match(im, 1035, 215, 150, 9)
        if few:
            self._rule(im, 230, 215, 150, -14)
        else:
            self._rule(im, 250, 505, 170, -14)
        self._text(im, f"{n}試合の記録", 640, 560, 60, stroke=14)

    def _mosaic(self, im: Image) -> None:
        """場面を敷き詰めて、自分の姿を浮かび上がらせる。"""
        kills = self.session.kills
        if not self._tiles or not kills:
            raise CannotDraw("使える場面がありません")
        target = np.zeros((H, W, 3), np.uint8)
        target[:] = self.them
        s = self.ink.splat(70, self.us)
        over(target, stretch(s, 1500 / s.shape[1]), 330, -420)
        hero = self._heroes[0]
        over(target, stretch(hero, 1830 / hero.shape[1]), 20, -70)
        tiles = [
            cv2.resize(
                _fill(_load(p), 640, 360)[30:330, 120:520],
                (20, 15),
                interpolation=cv2.INTER_AREA,
            )
            for p in self._tiles
        ]
        for j in range(48):
            for i in range(64):
                tile = tiles[int(self._random() * len(tiles))]
                im[j * 15 : j * 15 + 15, i * 20 : i * 20 + 20] = tile
        im[:] = cv2.addWeighted(im, 0.58, target, 0.42, 0)
        small = cv2.resize(target, (64, 48), interpolation=cv2.INTER_AREA)
        flat = np.repeat(np.repeat(small, 15, 0), 20, 1)
        y, x = np.mgrid[0:H, 0:W]
        inside = ((x % 20 < 19) & (y % 15 < 14))[..., None] * 0.36
        im[:] = (im * (1 - inside) + flat * inside).astype(np.uint8)
        f = np.arange(W, dtype=np.float32) / W
        dark = np.interp(f, (0, 0.45, 0.62), (0.816, 0.44, 0))[None, :, None]
        im[:] = (im * (1 - dark) + np.array((20, 10, 10)) * dark).astype(
            np.uint8
        )
        self._match(im, 105, 108, 180)
        self._rule(im, 300, 112, 180, -10)
        text = f"{len(kills)}試合で"
        self._text(im, text, 255, 275, 100, stroke=22)
        text = f"{sum(kills)}人"
        self._text(im, text, 392, 440, 232, stroke=42, color=_YELLOW, turn=-3)
        self._text(im, "たおした", 370, 632, 150, stroke=30, turn=-3)

    def _broken(self, im: Image) -> None:
        """割れた画面。左は連敗の灰色、右は連勝の色。"""
        if not self._tiles:
            raise CannotDraw("使える場面がありません")
        cx, cy, n = 640, 340, 16
        for i in range(n):
            bright = math.cos((i + 0.5) / n * 6.283) > -0.12
            a = i / n * 6.283 + math.sin(i * 7) * 0.07
            b = (i + 1) / n * 6.283 + math.sin(((i + 1) % n) * 7) * 0.07
            m, off = (a + b) / 2, 14 + self._random() * 24
            left = min(760, max(0, cx + 430 * math.cos(m) - 300)) - 60
            top = min(380, max(0, cy + 260 * math.sin(m) - 180)) - 40
            shot = _fill(
                _load(self._tiles[i * 5 % len(self._tiles)]), 720, 405
            )
            shot = (
                _vivid(shot, 1.5, 1.1)
                if bright
                else _dim(_vivid(shot, 0), 0.5)
            )
            layer = np.zeros((H, W, 4), np.uint8)
            over(layer, _opaque(shot), left, top)
            shape = np.zeros((H, W), np.uint8)
            quad = [
                (cx + r * math.cos(q), cy + r * math.sin(q))
                for q, r in ((a, 90), (a, 950), (b, 950), (b, 80))
            ]
            cv2.fillPoly(
                shape,
                [np.array(quad).round().astype(np.int32)],
                (255,),
                cv2.LINE_AA,
            )
            layer[..., 3] = np.minimum(layer[..., 3], shape)
            turn = self._random() * 4 - 2
            move = cv2.getRotationMatrix2D((W / 2, H / 2), -turn, 1)
            move = move + np.array(
                [[0, 0, off * math.cos(m)], [0, 0, off * math.sin(m)]]
            )
            layer = cv2.warpAffine(layer, move, (W, H)).astype(np.uint8)
            edge = layer[..., 3].astype(np.float32) / 255
            glow = cv2.GaussianBlur(edge, (0, 0), 3)
            dark = cv2.GaussianBlur(np.roll(edge, (12, 8), (0, 1)), (0, 0), 6)
            over(im, _solid(dark.astype(np.float32), (0, 0, 0)), 0, 0)
            over(im, _solid((glow * 1.8).astype(np.float32), _WHITE), 0, 0)
            over(im, layer, 0, 0)
        self._picture(im, self.ink.splat(70, self.us), cx + 20, cy - 20, 880)
        self._picture(im, self._heroes[0], 640, 560, 760)
        s = self.session
        up, down = s.streak(True), s.streak(False)
        before, after = s.xp_during(down), s.xp_during(up)
        climbed = before is not None and after is not None and after > before
        text = f"{down.length}連敗"
        self._text(im, text, 215, 330, 140, turn=-8, color=_PALE, stroke=26)
        text = f"{up.length}連勝"
        self._text(im, text, 1020, 300, 158, turn=-6, color=_YELLOW, stroke=34)
        if climbed:
            self._text(
                im,
                f"XP{before}",
                205,
                455,
                74,
                turn=-8,
                color=_PALE,
                stroke=18,
            )
            self._text(im, f"XP{after}", 1040, 440, 86, turn=-6, stroke=22)
        self._text(im, "からの", 640, 620, 130, turn=-4, stroke=28)
        self._match(im, 120, 120, 190, -8)
        self._rule(im, 1165, 115, 180, 10)

    def _crowd(self, im: Image) -> None:
        """窓いっぱいの、色とりどりのソマル。"""
        im[:] = (48, 18, 27)
        matches = self.session.matches
        for i, color in enumerate(_COLORS):
            won = matches[i % len(matches)].won
            name = (
                ("proud", "wow", "medal", "point")[i % 4]
                if won
                else ("fight", "full", "gape")[i % 3]
            )
            row = 0 if i < 5 else 1 if i < 11 else 2
            k, count = i - (0, 5, 11)[row], (5, 6, 5)[row]
            s = draw_pose(self.assets, name, color, 480, close_up=True)
            ys, xs = np.where(s[..., 3] > 60)
            s = s[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
            x = (k + 0.5) * W / count + (self._random() - 0.5) * 50
            wide = (340, 345, 390)[row]
            turn = (self._random() - 0.5) * 54
            self._picture(im, s, x, (150, 350, 575)[row], wide, turn)
        _window(im)
        s = self.session
        for x0, y0, x1, y1 in ((300, 560, 980, 710), (20, 20, 330, 170)):
            _panel(im, x0, y0, x1, y1)
        size = 108 if s.wins > 9 and s.losses > 9 else 128
        text = f"{s.wins}勝{s.losses}敗"
        self._text(im, text, 640, 635, size, color=(0, 176, 255), stroke=0)
        self._match(im, 100, 95, 110)
        self._rule(im, 235, 95, 140)

    def _faces(self, im: Image) -> None:
        """1枚＝1試合。灰色は負け。キルが少ないほど下へずれる。"""
        s, kills = self.session, self.session.kills
        if not kills:
            raise CannotDraw("キル数の分からない試合があります")
        n, most = len(kills), max(kills)
        best, wide = kills.index(most), W / n
        for i, (match, kill) in enumerate(zip(s.matches, kills, strict=True)):
            a, b = round(i * wide), round((i + 1) * wide) - 2
            strip = np.zeros((H, b - a, 3), np.uint8)
            strip[:] = _COLORS[(i * 5 + 3) % 16] if match.won else (85, 77, 74)
            hero = self._heroes[i % len(self._heroes)]
            z = stretch(hero, 2100 / hero.shape[1])
            z = _vivid(z, 1.3) if match.won else _dim(_vivid(z, 0), 0.7)
            over(strip, z, -a - 560, -335 + (most - kill) * 13)
            im[:, a:b] = strip
        for i, (match, kill) in enumerate(zip(s.matches, kills, strict=True)):
            if i != best:
                color = _WHITE if match.won else (189, 176, 170)
                size = min(50, wide * 0.62)
                x = (i + 0.5) * wide - 1
                self._text(im, str(kill), x, 48, size, stroke=12, color=color)
        x0, x1 = round(best * wide - 4), round((best + 1) * wide + 2)
        glow = np.zeros((H, W), np.float32)
        cv2.rectangle(glow, (x0, -10), (x1, 730), (1.0,), 16)
        soft = cv2.GaussianBlur(glow, (0, 0), 14).astype(np.float32)
        over(im, _solid(soft, _YELLOW), 0, 0)
        cv2.rectangle(im, (x0, -10), (x1, 730), _YELLOW, 9)
        x = (best + 0.5) * wide - 1
        y = 330 if x < 250 or x > 1030 else 130
        self._text(im, str(most), x, y, 112, turn=-5, color=_YELLOW, stroke=26)
        text = f"最多{most}キル"
        self._text(im, text, 455, 555, 136, stroke=30, color=_YELLOW, turn=-2)
        text = f"{s.wins}勝{s.losses}敗"
        self._text(im, text, 455, 665, 90, stroke=20)
        self._match(im, 100, 180, 170)
        self._rule(im, 1180, 180, 170, -10)


def _kana(match_name: str) -> str:
    return {
        "Xマッチ": "ｴｯｸｽﾏｯﾁ",
        "バンカラマッチ": "ﾊﾞﾝｶﾗﾏｯﾁ",
        "レギュラーマッチ": "ﾚｷﾞｭﾗｰﾏｯﾁ",
        "フェスマッチ": "ﾌｪｽﾏｯﾁ",
        "イベントマッチ": "ｲﾍﾞﾝﾄﾏｯﾁ",
    }.get(match_name, match_name)


def _crayon_marks(s: Image, seed: int) -> Image:
    """線をよろけさせ、塗りむらを抜いて、クレヨンで書いたように見せる。"""
    h, w = s.shape[:2]
    rng = np.random.default_rng(seed + 4)

    def wave(step: float) -> Floats:
        size = (int(h / step) + 2, int(w / step) + 2)
        n = rng.normal(size=size).astype(np.float32)
        out = cv2.resize(n, (w, h), interpolation=cv2.INTER_CUBIC)
        return out.astype(np.float32)

    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    s = cv2.remap(
        s,
        x + 2.6 * wave(28),
        y + 2.6 * wave(28),
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(0, 0, 0, 0),
    ).astype(np.uint8)
    rough = cv2.GaussianBlur(
        rng.normal(size=(h, w)).astype(np.float32), (0, 0), 0.9, sigmaY=1.7
    )
    rough = rough / rough.std()
    keep = np.clip(1.1 - 0.75 * rough, 0, 1)
    s[..., 3] = (s[..., 3] * keep).astype(np.uint8)
    return s


def _rounded(w: int, h: int, r: int) -> Floats:
    m = np.zeros((h, w), np.uint8)
    cv2.rectangle(m, (r, 0), (w - r, h), (255,), -1)
    cv2.rectangle(m, (0, r), (w, h - r), (255,), -1)
    for at in ((r, r), (w - r, r), (r, h - r), (w - r, h - r)):
        cv2.circle(m, at, r, (255,), -1, cv2.LINE_AA)
    return m.astype(np.float32) / 255


def _panel(im: Image, x0: int, y0: int, x1: int, y1: int) -> None:
    w, h = x1 - x0, y1 - y0
    over(im, _solid(_rounded(w, h, 20), _WHITE), x0, y0)
    over(im, _solid(_rounded(w - 16, h - 16, 14), _INK), x0 + 8, y0 + 8)


def _window(im: Image) -> None:
    """丸い窓の枠と、ガラスの照り返し。"""
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    a = math.radians(115 - 90)
    along = x * math.cos(a) + y * math.sin(a)
    f = along / (W * math.cos(a) + H * math.sin(a))
    shine = np.interp(
        f,
        (0.30, 0.34, 0.41, 0.45, 0.60, 0.63, 0.66, 0.70),
        (0, 0.33, 0.33, 0, 0, 0.2, 0.2, 0),
    )
    over(im, _solid(shine.astype(np.float32), _WHITE), 0, 0)
    inner = np.zeros((H, W), np.float32)
    inner[34 : H - 34, 34 : W - 34] = _rounded(W - 68, H - 68, 56)
    shade = 1 - cv2.GaussianBlur(inner, (0, 0), 18)
    over(im, _solid((shade * 0.9).astype(np.float32), (0, 0, 0)), 0, 0)
    over(im, _solid(1 - inner, (216, 206, 201)), 0, 0)


def _glass_body(im: Image) -> Floats:
    """なめているソマルと舌。"""
    b, g, r = (im[..., i].astype(np.float32) for i in range(3))
    pink = ((r - g > 25) & (b > 60)).astype(np.uint8)
    m = np.where(pink > 0, cv2.GC_PR_FGD, cv2.GC_PR_BGD).astype(np.uint8)
    m[cv2.erode(pink, np.ones((9, 9), np.uint8)) > 0] = cv2.GC_FGD
    m[(g - r > 25) & (g - b > 15) & (r < 70)] = cv2.GC_BGD
    cv2.setRNGSeed(0)
    cv2.grabCut(
        im,
        m,
        (0, 0, 1, 1),
        np.zeros((1, 65)),
        np.zeros((1, 65)),
        6,
        cv2.GC_INIT_WITH_MASK,
    )
    a = ((m == cv2.GC_FGD) | (m == cv2.GC_PR_FGD)).astype(np.uint8)
    for polygon in _GLASS_BODY:
        cv2.fillPoly(a, [np.array(polygon, np.int32)], (1,))
    n, lab, st, _ = cv2.connectedComponentsWithStats(a)
    big = [i for i in range(1, n) if st[i, 4] > 3000]
    a = np.isin(lab, big).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(1 - a)
    holes = [i for i in range(1, n) if st[i, 4] < 400]
    a[np.isin(lab, holes)] = 1  # 体に付いた水滴の穴
    thin = cv2.erode(a, np.ones((3, 3), np.uint8)).astype(np.float32)
    return cv2.GaussianBlur(thin, (0, 0), 1.0).astype(np.float32)


def _behind_glass(im: Image, scene: Image) -> Image:
    """ガラスの向こうの緑だけを scene にする。曇りと水滴は残す。"""
    f, back = im.astype(np.float32), scene.astype(np.float32)
    b, g, r = f[..., 0], f[..., 1], f[..., 2]
    a = _glass_body(im)
    back *= 1 - 0.55 * cv2.GaussianBlur(a, (0, 0), 22)[..., None]
    fog = np.clip((np.minimum(b, r) - 60) / 195, 0, 1)[..., None] * 0.6
    back = back * (1 - fog) + 255 * fog
    ink = np.clip((np.minimum(r, g) - b - 12) / 70, 0, 1)
    back = back * (1 - ink[..., None]) + f * ink[..., None]
    # 体のふちに残る緑かぶりを落とす。インクの黄緑は残す
    edge = (a < 0.98) & (ink < 0.3)
    clean = f.copy()
    clean[..., 1] = np.where(edge, np.minimum(g, np.maximum(b, r)), g)
    out = clean * a[..., None] + back * (1 - a[..., None])
    return out.clip(0, 255).astype(np.uint8)


def save_png(im: Image, path: Path) -> None:
    """YouTube のサムネイルの上限（2MB）に収まる PNG で書く。"""
    picture = PILImage.fromarray(im[..., ::-1].copy())
    picture.save(path, optimize=True)
    if path.stat().st_size > _MAX_BYTES:  # 色数を減らす
        picture.quantize(256).save(path, optimize=True)
