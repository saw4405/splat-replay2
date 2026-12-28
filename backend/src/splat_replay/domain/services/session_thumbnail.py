"""まとめた試合の成績から、サムネイルの案を選ぶ。"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal, get_args

Design = Literal[
    "eye",  # 目玉
    "glass",  # ガラスをなめる
    "gift",  # プレゼント箱
    "coaster",  # XPコースター
    "crayon",  # 5歳児の絵
    "board",  # 捜査ボード
    "mosaic",  # モザイク画
    "broken",  # 割れた画面
    "crowd",  # カラフルなソマル
    "faces",  # 1試合1枚の顔
]
DESIGNS: tuple[Design, ...] = get_args(Design)


@dataclass(frozen=True)
class SessionMatch:
    won: bool | None
    kill: int | None  # アシスト込み
    xp: int | None
    follows_gap: bool = False  # 直前に、結果の分からない試合がある


@dataclass(frozen=True)
class Streak:
    """続いた勝ち・負け。無ければ length は 0。"""

    start: int
    length: int

    @property
    def end(self) -> int:
        return self.start + self.length


@dataclass(frozen=True)
class Session:
    """1本の動画に入る試合。古い順。"""

    matches: tuple[SessionMatch, ...]

    @property
    def wins(self) -> int:
        return sum(m.won is True for m in self.matches)

    @property
    def losses(self) -> int:
        return sum(m.won is False for m in self.matches)

    @property
    def is_complete(self) -> bool:
        """すべての試合の勝敗が分かっているか。"""
        return all(
            m.won is not None and not m.follows_gap for m in self.matches
        )

    @property
    def xps(self) -> tuple[tuple[int, int], ...]:
        """読めた XP（何試合目か, 値）。"""
        return tuple(
            (i + 1, m.xp)
            for i, m in enumerate(self.matches)
            if m.xp is not None
        )

    @property
    def kills(self) -> tuple[int, ...] | None:
        """試合ごとのキル数。1つでも分からなければ None。"""
        out = tuple(m.kill for m in self.matches if m.kill is not None)
        return out if len(out) == len(self.matches) else None

    def streak(self, won: bool) -> Streak:
        """いちばん長い連勝（連敗）。同じ長さなら後のほう。"""
        best, n = Streak(0, 0), 0
        for i, m in enumerate(self.matches):
            if m.follows_gap:
                n = 0
            n = n + 1 if m.won is won else 0
            if n and n >= best.length:
                best = Streak(i - n + 1, n)
        return best

    def xp_during(self, streak: Streak) -> int | None:
        """その連勝・連敗の間に、最後に読めた XP。"""
        seen = [v for i, v in self.xps if streak.start < i <= streak.end]
        return seen[-1] if seen else None


def rate_designs(
    session: Session, scenes: int, heroes: int
) -> dict[Design, int]:
    """作れる案と、推す強さ。

    3 はその回いちばんの話題、2 は話題がある、1 はいつでも出せる。scenes は
    場面を抜けた試合の数、heroes は自分の姿を抜けた試合の数。
    """
    n, wins, losses = len(session.matches), session.wins, session.losses
    up, down = session.streak(True), session.streak(False)
    xps = [v for _, v in session.xps]
    kills = session.kills
    out: dict[Design, int] = {}
    if scenes:
        out["eye"] = 1
        out["glass"] = 2 if xps else 1
        if up.length >= 3:
            out["gift"] = 3 if up.length >= 5 else 2
    swing = max(xps) - min(xps) if xps else 0
    bumpy = any(b < a for a, b in pairwise(xps)) and any(
        b > a for a, b in pairwise(xps)
    )
    if len(set(xps)) >= 3 and swing >= 30 and bumpy:
        out["coaster"] = 3 if swing >= 60 else 2
    if session.is_complete:
        out["crayon"] = 1
        if losses >= 2 and 4 <= n <= 16 and scenes == n:
            out["board"] = 3 if losses > wins else 2 if losses >= 3 else 1
        if wins > losses and n >= 5:
            out["crowd"] = 2 if wins >= 2 * losses else 1
    if not heroes:
        return out
    if kills and sum(kills) >= 40 and scenes:
        out["mosaic"] = 3 if sum(kills) >= 150 else 2
    turned = down.end <= up.start and not any(
        m.follows_gap for m in session.matches[down.end : up.start + 1]
    )
    if scenes and down.length >= 2 and up.length >= 3 and turned:
        out["broken"] = 3
    if session.is_complete and kills and 8 <= n <= 18:
        out["faces"] = 3 if max(kills) >= 15 else 2
    return out


def choose_design(
    rated: dict[Design, int], used: Sequence[str], skip: Collection[str] = ()
) -> Design | None:
    """強い案を優先し、直近に使った案は下げる。used は古い順。"""
    left = [d for d in DESIGNS if d in rated and d not in skip]
    if not left:
        return None

    def score(design: Design) -> tuple[float, int, int]:
        penalty = 0.0
        if used and used[-1] == design:
            penalty = 1.5
        elif design in used[-4:]:
            penalty = 0.75
        last = max((i for i, u in enumerate(used) if u == design), default=-1)
        return rated[design] - penalty, -last, -DESIGNS.index(design)

    return max(left, key=score)
