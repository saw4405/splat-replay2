"""登場シーンとリザルトで見せる、1試合の顔ぶれと成績。

確かに読めなかった値は ``None`` か空にし、推測で埋めない。
"""

from __future__ import annotations

from dataclasses import dataclass

from .weapon_special import special_of

_RATE_LEAST = 5  # 勝率を言うのに要る試合数

Team = tuple[str | None, str | None, str | None, str | None]


@dataclass(frozen=True)
class OwnKill:
    t: float
    slot: int | None  # 相手の枠。画面の左から


@dataclass(frozen=True)
class OwnFall:
    """やられた時刻と、何でやられたか。"""

    t: float
    until: float
    cause: str | None = None
    by_weapon: bool = False


@dataclass(frozen=True)
class Medal:
    name: str | None
    gold: bool


@dataclass(frozen=True)
class Tally:
    """リザルト画面の成績。kill はアシスト込み。"""

    kill: int
    death: int
    special: int


@dataclass(frozen=True)
class Standing:
    """同じステージとルールで、この試合より前の勝敗。"""

    stage: str
    rule: str
    won: int
    lost: int

    @property
    def total(self) -> int:
        return self.won + self.lost

    @property
    def percent(self) -> int | None:
        """勝率。数試合では偏りが大きいので言わない。"""
        if self.total < _RATE_LEAST:
            return None
        return round(100 * self.won / self.total)


@dataclass(frozen=True)
class MatchStory:
    own_slot: int | None
    us: Team
    them: Team
    kills: tuple[OwnKill, ...]
    falls: tuple[OwnFall, ...]
    tally: Tally
    day: tuple[int, int]  # 月, 日
    points: int | None = None
    medals: tuple[Medal, ...] = ()
    spawn_at: float | None = None  # 登場シーンから試合の表示に替わる時刻
    board_at: float | None = None  # 個人リザルトの板が出そろう時刻

    @property
    def own_weapon(self) -> str | None:
        return None if self.own_slot is None else self.us[self.own_slot]

    @property
    def special_name(self) -> str | None:
        return special_of(self.own_weapon)

    def has_medal(self, name: str) -> bool:
        return any(m.name == name for m in self.medals)


@dataclass(frozen=True)
class MatchRecord:
    """これまでの試合と比べるために残す、1試合の記録。"""

    key: str
    pattern: str | None  # 使ったリザルトの型
    points: int | None
    life: float  # やられずにいた最長の秒数
