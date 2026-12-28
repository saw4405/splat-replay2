"""登場とリザルトを描くための、1試合分の部品と置き方。"""

from __future__ import annotations

from collections.abc import Callable, Hashable
from pathlib import Path
from typing import Literal, cast

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import MatchReading
from splat_replay.domain.models.match_story import MatchStory
from splat_replay.domain.services.match_result import Rival

from ..assets import DecorationAssets
from .character import SIZE, SPRITE, Character, blend_cels
from .compositing import Color, Floats, Image, back, ease, fit, over, sticker
from .headline import INK, Row, headline, tidy
from .ink import InkArt
from .poses import draw_pose

W, H = 1920, 1080
_SAD = 262  # しょんぼりする原画


def noise(rng: np.random.Generator, shape: tuple[int, int]) -> Floats:
    return rng.normal(size=shape).astype(np.float32)


def stretch(s: Image, k: float, *, smooth: bool = False) -> Image:
    way = cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR
    return cv2.resize(
        s,
        None,
        fx=k,
        fy=k,
        interpolation=cv2.INTER_CUBIC if smooth else way,
    ).astype(np.uint8)


def shade(c: Color, k: float, plus: float = 0) -> Color:
    """明るさを変えた色。"""
    b, g, r = (min(255, int(v * k + plus)) for v in c)
    return b, g, r


def paste(im: Image, s: Image, cx: float, cy: float) -> None:
    """中心を合わせて置く。"""
    over(im, s, cx - s.shape[1] / 2, cy - s.shape[0] / 2)


def grow(im: Image, s: Image, x: float, y: float, k: float) -> None:
    """(x, y) を下端の中央にして、k 倍で置く。"""
    if k <= 0.02:
        return
    z = (
        s
        if abs(k - 1) < 0.004
        else cv2.resize(
            s, None, fx=k, fy=k, interpolation=cv2.INTER_LINEAR
        ).astype(np.uint8)
    )
    over(im, z, x - z.shape[1] / 2, y - z.shape[0])


def rise(
    im: Image, s: Image, x: float, y: float, u: float, far: float = 460
) -> None:
    """画面の下から弾んで出てくる。u は出始めてからの秒。"""
    if u > 0:
        grow(im, s, x, y + far * (1 - back(u / 0.25)), 1)


def drop(
    im: Image,
    s: Image,
    cx: float,
    cy: float,
    u: float,
    big: float = 1.7,
    seconds: float = 0.16,
) -> None:
    """手前から判子のように叩きつける。"""
    if u <= 0:
        return
    k = 1 + (big - 1) * (1 - ease(u / seconds))
    z = s
    if k >= 1.004:
        z = cv2.resize(
            s, None, fx=k, fy=k, interpolation=cv2.INTER_LINEAR
        ).astype(np.uint8)
    x, y = cx - z.shape[1] / 2, cy - z.shape[0] / 2
    over(im, z, x, y, min(1, u / seconds * 1.6))


def slide(
    im: Image,
    s: Image,
    cx: float,
    y: float,
    u: float,
    dx: float = 0,
    dy: float = 0,
) -> None:
    """外から滑り込む。"""
    if u > 0:
        k = 1 - ease(u / 0.16)
        over(im, s, cx - s.shape[1] / 2 + dx * k, y + dy * k)


def tumble(
    im: Image, s: Image, degrees: float, k: float, cx: float, cy: float
) -> None:
    """絵を回して縮め、影を付けて中心に置く。"""
    h, w = s.shape[:2]
    m = cv2.getRotationMatrix2D((w / 2, h / 2), degrees, k)
    m[:, 2] += (cx - w / 2, cy - h / 2)
    z = cv2.warpAffine(
        s, m, (W, H), flags=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR
    ).astype(np.uint8)
    shadow = np.zeros((H, W, 4), np.uint8)
    shadow[..., 3] = cv2.GaussianBlur(z[..., 3], (0, 0), 14) // 2
    over(im, shadow, 12, 18)
    over(im, z, 0, 0)


def solid(w: int, h: int, color: Color) -> Image:
    out = np.zeros((h, w, 4), np.uint8)
    out[:] = (*color, 255)
    return out


def rays(color: Color, cx: int, cy: int, *, dots: bool = True) -> Image:
    """放射状の筋と、外側ほど大きい網点の背景。"""
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    d = np.hypot(x - cx, y - cy)
    k = 0.72 + 0.28 * (np.sin(np.arctan2(y - cy, x - cx) * 22) > 0)
    k = k + 0.18 * np.clip(1 - d / 900, 0, 1)
    if dots:
        r = np.clip((d - 350) / 1500, 0, 0.8) * 15
        at = np.hypot((x + y) % 30 - 15, (x - y) % 30 - 15)
        k = k * np.where(at < r, 0.72, 1)
    out = np.array(color, np.float32) * k[..., None]
    return out.clip(0, 255).astype(np.uint8)


def paper(seed: int, base: Color, w: int, h: int) -> Image:
    """紙の地。"""
    rng = np.random.default_rng(seed)
    n = cv2.resize(noise(rng, (24, 42)), (w, h), interpolation=cv2.INTER_CUBIC)
    g = cv2.GaussianBlur(noise(rng, (h, w)), (0, 0), 0.8)
    k = (1 + 0.02 * n + 0.03 * g)[..., None]
    out = np.array(base, np.float32) * k
    return out.clip(0, 255).astype(np.uint8)


class Stage:
    """1試合分の色・文字・人物。重い絵は1回だけ作る。"""

    def __init__(
        self,
        assets: DecorationAssets,
        match: MatchReading,
        story: MatchStory,
        character: Character,
        ink: InkArt,
        shape: int,
        folder: Path | None = None,
        rival: Rival | None = None,
    ) -> None:
        self.assets = assets
        self.match = match
        self.story = story
        self.character = character
        self.ink = ink
        self.shape = shape
        self.folder = folder
        self.rival = rival
        self.us, self.them = tidy(match.us), tidy(match.them)
        self.font = assets.font
        self.won = match.finish is not None and match.finish.kind == "win"
        # 締めの色。勝ちは自チーム、負けは相手
        self.main = self.us if self.won else self.them
        self.other = self.them if self.won else self.us
        self._made: dict[Hashable, object] = {}

    def once[T](self, key: Hashable, make: Callable[[], T]) -> T:
        if key not in self._made:
            self._made[key] = make()
        return cast(T, self._made[key])

    def rays(
        self, color: Color, cx: int, cy: int, *, dots: bool = True
    ) -> Image:
        return self.once(
            ("rays", color, cx, cy, dots),
            lambda: rays(color, cx, cy, dots=dots),
        )

    def tag(self, rows: tuple[Row, ...], tall: int, wide: float) -> Image:
        """チーム色を敷いた見出し。"""

        def make() -> Image:
            s = headline(rows, self.us, self.them, self.shape, self.font)
            ys, xs = np.where(s[..., 3] > 8)
            s = s[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
            k = tall / 100
            s = cv2.resize(s, None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
            return fit(s.astype(np.uint8), wide)

        return self.once(("tag", rows, tall, wide), make)

    def label(
        self,
        text: str,
        role: Literal["us", "them", "key"],
        tall: int,
        wide: float,
    ) -> Image:
        return self.tag(((text, 100, role),), tall, wide)

    def pose(
        self,
        name: str,
        color: Color,
        height: int,
        *,
        flip: bool = False,
        rim: bool = True,
    ) -> Image:
        return self.once(
            ("pose", name, color, height, flip, rim),
            lambda: draw_pose(
                self.assets, name, color, height, flip=flip, rim=rim
            ),
        )

    def _picture(self, name: str) -> Image:
        assert self.folder is not None
        path = self.folder / f"{name}.png"
        im = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if im is None:
            raise FileNotFoundError(f"抜いた絵がありません: {name}")
        return im.astype(np.uint8)

    def person(self, name: Literal["me", "foe"], tall: int) -> Image:
        """録画から抜いた人物。"""

        def make() -> Image:
            s = self._picture(name)
            s = stretch(s, tall / s.shape[0], smooth=True)
            return sticker(s, 8, 8, 16)

        return self.once((name, tall), make)

    def medals(self) -> list[Image]:
        def make() -> list[Image]:
            assert self.folder is not None
            n = len(list(self.folder.glob("medal*.png")))
            return [self._picture(f"medal{i}") for i in range(n)]

        return self.once("medals", make)

    def suspect(self, slot: int) -> Image:
        return self.once(
            ("suspect", slot), lambda: self._picture(f"suspect{slot}")
        )

    def splat(self, n: int, color: Color, k: float) -> Image:
        return self.once(
            ("splat", n, color, round(k, 3)),
            lambda: stretch(self.ink.splat(n, color), k),
        )

    def splat_at(
        self,
        im: Image,
        t: float,
        cx: float,
        cy: float,
        k: float,
        color: Color,
        life: float,
    ) -> None:
        """t秒目の飛沫。0.3秒で開き切り、その後は垂れながら消える。"""
        if not 0 <= t < life:
            return
        n = 11 + (t / 0.30) ** 0.7 * 44 if t < 0.30 else 55 + (t - 0.30) * 34
        s = stretch(
            self.ink.splat(int(n), color), k * (0.75 + 0.25 * ease(t / 0.18))
        )
        x, y = cx - s.shape[1] / 2, cy - s.shape[0] / 2
        over(im, s, x, y, ease((life - t) / 0.35))

    def mate(
        self, tall: int, glad: str = "proud", *, flip: bool = True
    ) -> Image:
        """画面に添えるソマル。負けた試合と、負け越した相手の前では喜ばない。"""
        r = self.rival
        lost_duel = glad == "wow" and r is not None and r.won < r.lost
        if self.won and not lost_duel:
            return self.pose(glad, self.us, tall, flip=flip)

        def make() -> Image:
            s = self.character.body(blend_cels(_SAD), 1.0, 0.0)[:518]
            s = stretch(s, SIZE / SPRITE * 1.4)
            s = sticker(s[:, ::-1].copy(), 0, 7, 14)
            ys, xs = np.where(s[..., 3] > 60)
            s = s[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
            k = tall / s.shape[0]
            return cv2.resize(
                s, None, fx=k, fy=k, interpolation=cv2.INTER_AREA
            ).astype(np.uint8)

        return self.once(("sad", tall), make)

    def tally(self) -> str:
        """登場の問いへの答え。因縁が無い試合は、画面にある撃破の数。"""
        r = self.rival
        if r:
            answer = f"{r.won}回たおして{r.lost}回やられた"
            return f"因縁の{r.weapon}を{answer}"
        return f"この試合で{self.story.tally.kill}人たおした（アシスト込み）"

    def answer(
        self,
        im: Image,
        u: float,
        cx: float,
        cy: float,
        wide: float,
        tall: int = 64,
    ) -> None:
        """登場で「このあとN回ぶつかる！」と聞いた試合では、必ず答える。"""
        if self.rival and u > 0:
            drop(im, self.label(self.tally(), "us", tall, wide), cx, cy, u)

    def day(self) -> str:
        month, day = self.story.day
        return f"{month}/{day}"


__all__ = ["INK", "H", "Stage", "W"]
