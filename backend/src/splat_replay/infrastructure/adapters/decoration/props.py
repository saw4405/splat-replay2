"""登場とリザルトの演出に使う絵を、録画から1回だけ抜いておく。

描画は細かく区切って別々のプロセスで行うので、時間のかかる切り抜きは先に
済ませ、置き場所だけを渡す。
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import MatchReading
from splat_replay.domain.models.match_story import (
    MatchRecord,
    MatchStory,
    Tally,
)
from splat_replay.domain.services.match_result import (
    BOARD_SECONDS,
    NEEDS_FOE,
    NEEDS_HERO,
    Best,
    Panel,
    Pattern,
    Rival,
    best_of,
    choose_pattern,
    find_rival,
    fitting_patterns,
    highlight_panels,
    longest_life,
    overtime_kills,
    regular_customer,
)

from .assets import DecorationAssets
from .errors import DecorationError
from .gate import Gate
from .media import read_frames
from .painting.compositing import Image
from .painting.headline import tidy

# 登場の立ち位置は全試合で同じ。相手の枠ごとの (体の中心x, 頭の上y, 足元y)
FOE_SEATS = (
    (1465, 150, 745),
    (1025, 215, 700),
    (655, 320, 745),
    (400, 335, 700),
)
_FOE_WIDTHS = ((270, 250), (220, 220), (110, 200), (240, 92))
_FACE_BEFORE = 0.35  # 相手の姿を抜く、表示に替わる何秒前か
_CUTOUT_TIMEOUT = 60


@dataclass(frozen=True)
class SpawnPlan:
    at: float  # 試合の表示に替わる時刻
    rival: Rival | None  # リザルトで答えを出せるときだけ


@dataclass(frozen=True)
class ResultPlan:
    pattern: Pattern
    begin: float  # 元の画面を丸のみし始める時刻
    late: bool  # 板が最初から出ている試合か
    folder: Path  # 抜いた絵の置き場所
    rival: Rival | None
    panels: tuple[Panel, ...]
    peaks: tuple[float, ...]  # コマごとの山の時刻
    extra: tuple[tuple[float, ...], float] | None
    regular: tuple[int, int] | None  # 相手の枠, 回数
    life: tuple[float, float]
    best: Best | None
    recent: Tally | None  # 最近の試合の最多
    past_points: tuple[int, ...]


@dataclass(frozen=True)
class ScenePlans:
    """登場シーンとリザルト。どちらも、出せないときは None。"""

    source: Path
    story: MatchStory
    spawn: SpawnPlan | None
    result: ResultPlan | None


def _picture(path: Path, t: float, gate: Gate) -> Image:
    for f in read_frames(path, fps=60, start=t - 0.004, count=1, gate=gate):
        return f
    raise DecorationError(f"{t:.1f}秒の映像を読めません")


class Cutter:
    """人物の切り抜き。macOS の前景抽出を使うので、ほかの環境では使えない。"""

    def __init__(self, assets: DecorationAssets, folder: Path) -> None:
        self._tool = assets.root / "cutout"
        self._folder = folder

    @property
    def available(self) -> bool:
        return sys.platform == "darwin" and self._tool.exists()

    def cut(self, im: Image, name: str) -> Image:
        """体だけを残し、明るさを整えた絵（BGRA）。"""
        source = self._folder / f"{name}-in.png"
        mask_file = self._folder / f"{name}-mask.png"
        cv2.imwrite(str(source), im)
        try:
            subprocess.run(
                [str(self._tool), str(source), str(mask_file)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=_CUTOUT_TIMEOUT,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise DecorationError(f"人物を切り抜けません: {exc}") from exc
        mask = cv2.imread(str(mask_file), cv2.IMREAD_GRAYSCALE)
        if mask is None or mask.shape != im.shape[:2]:
            raise DecorationError("人物が見つかりません")
        return lighten(_trim(_isolate(im, mask.astype(np.uint8))))


def _largest(mask: Image) -> Image:
    found, _ = cv2.findContours(
        (mask > 128).astype(np.uint8),
        cv2.RETR_EXTERNAL,
        cv2.CHAIN_APPROX_NONE,
    )
    if not found:
        raise DecorationError("人物が見つかりません")
    out = np.zeros_like(mask)
    cv2.drawContours(
        out, [max(found, key=lambda c: cv2.contourArea(c))], -1, (255,), -1
    )
    return out


def _isolate(im: Image, mask: Image) -> Image:
    # 床の線など、細い切れ端を落とす
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    opened = cv2.morphologyEx(_largest(mask), cv2.MORPH_OPEN, kernel)
    f = _largest(opened.astype(np.uint8))
    soft = cv2.GaussianBlur(f, (0, 0), 1)
    edge = cv2.dilate(f, np.ones((3, 3), np.uint8))
    return np.dstack([im, np.minimum(soft, edge)]).astype(np.uint8)


def _trim(s: Image) -> Image:
    ys, xs = np.where(s[..., 3] > 60)
    return s[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]


def lighten(s: Image, target: float = 118) -> Image:
    """広場の暗い照明を持ち上げ、試合ごとの明るさの差をそろえる。"""
    x = s[..., :3].astype(np.float32) / 255
    mean = float(x[s[..., 3] > 200].mean() * 255)
    g = np.log(target / 255) / np.log(max(mean, 8) / 255)
    x = x ** np.clip(g, 0.5, 1.0)
    gray = x.mean(2, keepdims=True)
    x = np.clip(gray + (x - gray) * 1.35, 0, 1)
    x = x * 0.55 + x * x * (3 - 2 * x) * 0.45
    out = np.dstack([(x * 255).clip(0, 255), s[..., 3]])
    return out.astype(np.uint8)


def _begin(path: Path, board: float, gate: Gate) -> tuple[float, bool]:
    """丸のみを始める時刻。板が最初から出ている試合では、幕が開くまで待つ。"""
    rows = [
        f[::20, ::20][:20, :12].astype(int)
        for f in read_frames(
            path, fps=60, start=board - 0.004, count=45, gate=gate
        )
    ]
    dark = [i for i, f in enumerate(rows) if np.abs(f - rows[-1]).mean() > 6]
    if dark and dark[0] == 0:
        return board + (dark[-1] + 2) / 60, True
    return board - 0.05, False


def _medals(f: Image) -> list[Image]:
    """表彰の札を、元の画面の画素のまま抜く。"""
    q = f[400:720, 880:1760]
    away = np.abs(q.astype(int) - np.array((22, 27, 27))).max(2) > 26
    on = cv2.morphologyEx(
        away.astype(np.uint8), cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8)
    )
    y, x = np.mgrid[0:320, 0:880].astype(np.float32)
    for i in (0, 1):  # 札どうしの飾りが触れるので、決まった並びで切り分ける
        line = 131 + 70 * i - (x - 235 - 178 * i) * 0.08
        on[np.abs(y - line) < 1.5] = 0
    n, lab, st, _ = cv2.connectedComponentsWithStats(on)
    big = [i for i in range(1, n) if st[i, 4] > 9000]
    out: list[Image] = []
    for i in sorted(big, key=lambda i: int(st[i, 1])):
        x0, y0, w, h = (int(v) for v in st[i, :4])
        found, _ = cv2.findContours(
            (lab == i).astype(np.uint8),
            cv2.RETR_EXTERNAL,
            cv2.CHAIN_APPROX_NONE,
        )
        shape = np.zeros(on.shape, np.uint8)
        cv2.drawContours(shape, found, -1, (255,), -1)
        s = np.dstack([q, shape])[y0 : y0 + h, x0 : x0 + w]
        out.append(s.astype(np.uint8))
    return out


def _suspects(f: Image) -> list[Image]:
    """登場の場面から、相手4人の胸から上を抜く。名前の札は入れない。"""
    out: list[Image] = []
    for x, top, foot in FOE_SEATS:
        h = round((foot - top) * 0.80)
        w = round(h * 400 / 560)
        x0, y0 = max(0, x - w // 2), max(0, top - 6)
        area = f[y0 : y0 + h, x0 : x0 + w]
        solid = np.full(area.shape[:2], 255, np.uint8)
        bright = lighten(np.dstack([area, solid]).astype(np.uint8), 122)
        out.append(
            cv2.resize(
                bright[..., :3], (400, 560), interpolation=cv2.INTER_CUBIC
            ).astype(np.uint8)
        )
    return out


def _peak(
    path: Path, times: Sequence[float], match: MatchReading, gate: Gate
) -> float:
    """続けて倒したうち、自分のインクがいちばん大きく弾けた撃破の時刻。"""
    if len(times) == 1:
        return times[0]
    one = np.array([[tidy(match.us)]], np.uint8)
    hue = int(cv2.cvtColor(one, cv2.COLOR_BGR2HSV)[0, 0, 0])

    def ink(t: float) -> float:
        f = _picture(path, t, gate)[268:800:4, 480:1440:4]
        z = cv2.cvtColor(np.ascontiguousarray(f), cv2.COLOR_BGR2HSV)
        d = np.abs(z[..., 0].astype(int) - hue)
        near = np.minimum(d, 180 - d) < 13
        return float((near & (z[..., 1] > 110)).mean())

    return max(times, key=lambda t: ink(t + 0.05) - ink(t - 0.35))


class ResultPlanner:
    """使える型を選び、要る絵だけを抜く。"""

    def __init__(
        self,
        path: Path,
        match: MatchReading,
        story: MatchStory,
        assets: DecorationAssets,
        folder: Path,
        gate: Gate,
    ) -> None:
        self._path = path
        self._match = match
        self._story = story
        self._folder = folder
        self._gate = gate
        self._cutter = Cutter(assets, folder)
        self._spawn_frame: Image | None = None

    def plan(
        self,
        recent: Sequence[Tally],
        records: Sequence[MatchRecord],
        only: Pattern | None = None,
        *,
        photographed: bool = False,
    ) -> ResultPlan | None:
        """作れない型は外して選び直す。どれも作れなければ None。

        only は、見本を作るときに型を決め打ちする指定。photographed なら、
        勝敗画面の写真と同じ場面を見せる「ハイライト」を選ばない。
        """
        match, story = self._match, self._story
        board = story.board_at
        if board is None or match.duration - board < BOARD_SECONDS:
            return None
        begin, late = _begin(self._path, board, self._gate)
        rival = find_rival(story)
        fits: list[Pattern] = fitting_patterns(match, story, recent, records)
        if only:
            fits = [p for p in fits if p == only]
        elif photographed:
            fits = [p for p in fits if p != "hi"]
        with contextlib.suppress(DecorationError):
            self._cut_hero(begin, late)  # サムネイルでも使う
        used = [r.pattern for r in records]
        while pattern := choose_pattern(fits, used):
            try:
                self._prepare(pattern, begin, late, rival)
                break
            except DecorationError as exc:
                print(f"リザルトの型 {pattern} を使えません: {exc}")
                fits.remove(pattern)
        else:
            return None
        panels = highlight_panels(match) if pattern == "hi" else ()
        extra = overtime_kills(match, story)
        points = tuple(r.points for r in records if r.points is not None)
        return ResultPlan(
            pattern=pattern,
            begin=begin,
            late=late,
            folder=self._folder,
            rival=rival,
            panels=panels,
            peaks=tuple(
                _peak(self._path, p.times or (p.t,), match, self._gate)
                for p in panels
            ),
            extra=extra,
            regular=regular_customer(story),
            life=longest_life(match, story),
            best=best_of(story, match.duration, recent),
            recent=(
                Tally(
                    max(p.kill for p in recent),
                    max(p.death for p in recent),
                    max(p.special for p in recent),
                )
                if recent
                else None
            ),
            past_points=points,
        )

    def _prepare(
        self,
        pattern: Pattern,
        begin: float,
        late: bool,
        rival: Rival | None,
    ) -> None:
        if pattern in NEEDS_HERO:
            self._cut_hero(begin, late)
        if pattern in NEEDS_FOE and rival:
            self._cut_foe(rival.slot)
        if pattern in ("all", "regular"):
            for i, s in enumerate(_suspects(self._lineup())):
                self._save(f"suspect{i}", s)
        if pattern in ("want", "huge", "gold"):
            f = _picture(self._path, self._match.duration - 0.6, self._gate)
            for i, s in enumerate(_medals(f)):
                self._save(f"medal{i}", s)

    def _save(self, name: str, im: Image) -> None:
        cv2.imwrite(str(self._folder / f"{name}.png"), im)

    def _need_cutter(self) -> None:
        if not self._cutter.available:
            raise DecorationError("この環境では人物を切り抜けません")

    def _lineup(self) -> Image:
        """相手4人が並んでいるコマ。"""
        at = self._story.spawn_at
        if at is None:
            raise DecorationError("登場シーンが映っていません")
        if self._spawn_frame is None:
            self._spawn_frame = _picture(
                self._path, at - _FACE_BEFORE, self._gate
            )
        return self._spawn_frame

    def _cut_hero(self, begin: float, late: bool) -> None:
        if (self._folder / "me.png").exists():
            return
        self._need_cutter()
        f = _picture(self._path, begin if late else begin - 0.07, self._gate)
        # 板が最初から出ている試合は、板の手前までを抜く
        area = f[:, :776].copy() if late else f
        self._save("me", self._cutter.cut(area, "me"))

    def _cut_foe(self, slot: int) -> None:
        self._need_cutter()
        x, top, foot = FOE_SEATS[slot]
        a, b = _FOE_WIDTHS[slot]
        f = self._lineup()[
            max(0, top - 110) : foot - 50, max(0, x - a) : x + b
        ]
        self._save("foe", self._cutter.cut(f.copy(), "foe"))
