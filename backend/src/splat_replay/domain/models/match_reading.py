"""録画1試合から読み取った、時刻つきの出来事と状況。

時刻はすべて録画の先頭からの秒。確かに読めなかった値は ``None`` か空にし、
推測で埋めない。
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from functools import cached_property
from operator import attrgetter
from typing import Literal

Side = Literal["us", "them"]
MatchRule = Literal["area", "yagura", "hoko", "asari", "nawabari"]
EventKind = Literal[
    "kill",
    "gate",
    "lead",
    "lost",
    "ahead",
    "pinch",
    "wipe",
    "win",
    "lose",
]
Span = tuple[float, float]


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


@dataclass(frozen=True)
class MatchEvent:
    t: float
    kind: EventKind


@dataclass(frozen=True)
class CountStep:
    """値が変わった時刻と、変わった後の値。"""

    t: float
    value: int


@dataclass(frozen=True)
class SquadState:
    """変わり目ごとの8人の状態。1 生存 / S 満タン / x 倒れている。

    画面の左から順。読めない間は両方 ``None``。
    """

    t: float
    us: str | None
    them: str | None


@dataclass(frozen=True)
class Wipeout:
    """相手4人が全員倒れた瞬間。"""

    t: float
    allies: int | None  # 立っていた味方の人数。読めなければ None
    # 1人目から4人目まで倒れるのにかかった秒数。順番を追えなければ None
    seconds: float | None


@dataclass(frozen=True)
class Notice:
    t: float
    text: str


@dataclass(frozen=True)
class SpecialCharge:
    """自分のスペシャルが満タンだった区間と、その終わり方。

    how が down なら、倒れたがゲージは満タンのまま残った。復活後の続きは、
    resumed の付いた別の区間になる。
    """

    full: float
    end: float
    how: Literal["use", "death", "down", "end"]
    cut: bool = False
    resumed: bool = False


@dataclass(frozen=True)
class OwnDeath:
    t: float
    until: float
    by_special: bool = False


@dataclass(frozen=True)
class CountWhileDead:
    """倒れている間に進んだカウント。seen は画面でそれが見えた時刻。"""

    t: float
    seen: float | None
    us: int | None
    them: int | None


@dataclass(frozen=True)
class MatchReading:
    """1試合分の読み取り結果。"""

    rule: MatchRule
    duration: float
    zero: float
    total: int
    us: tuple[int, int, int]
    them: tuple[int, int, int]
    count_us: tuple[CountStep, ...]
    count_them: tuple[CountStep, ...]
    penalty_us: tuple[CountStep, ...]
    sway: tuple[CountStep, ...]
    raw_events: tuple[MatchEvent, ...]
    badge: tuple[CountStep, ...]
    hide: tuple[Span, ...]
    clock_spans: tuple[Span, ...]
    overtime_spans: tuple[Span, ...]
    dead_labels: tuple[Span, ...]
    alive_labels: tuple[Span, ...]
    squad: tuple[SquadState, ...]
    notices: tuple[Notice, ...]
    specials: tuple[SpecialCharge, ...]
    deaths: tuple[OwnDeath, ...]
    knockout: bool | None
    multi_kills: tuple[tuple[float, ...], ...]
    wiped: tuple[float, ...]
    while_dead: tuple[CountWhileDead, ...]
    wipeouts: tuple[Wipeout, ...] = ()
    maps: tuple[Span, ...] = ()
    # 試合全体で安定しなくても捨てていない編成の読み。その場の人数にだけ使う
    raw_squad: tuple[SquadState, ...] = ()

    @property
    def has_count(self) -> bool:
        return self.rule != "nawabari"

    @property
    def over(self) -> float:
        """時計が 0:00 になる時刻。"""
        return self.zero + self.total

    @cached_property
    def events(self) -> tuple[MatchEvent, ...]:
        return tuple(sorted(self.raw_events, key=lambda e: e.t))

    @cached_property
    def strikes(self) -> tuple[float, ...]:
        return tuple(e.t for e in self.events if e.kind == "kill")

    @cached_property
    def gates(self) -> tuple[float, ...]:
        return tuple(e.t for e in self.events if e.kind == "gate")

    @cached_property
    def swings(self) -> tuple[MatchEvent, ...]:
        """形勢と勝敗の変わり目。ナワバリは中立へ戻るときを数えない。"""
        found = [
            e for e in self.events if e.kind in ("lead", "lost", "win", "lose")
        ]
        if not self.has_count:
            found += [
                MatchEvent(s.t, "ahead" if s.value > 0 else "pinch")
                for s in self.sway
                if s.value
            ]
        return tuple(sorted(found, key=lambda e: e.t))

    @cached_property
    def finish(self) -> MatchEvent | None:
        """勝敗画面が出た時刻と勝敗。"""
        return next(
            (e for e in self.swings if e.kind in ("win", "lose")), None
        )

    @cached_property
    def _play_spans(self) -> tuple[Span, ...]:
        win = min(
            (e.t for e in self.events if e.kind in ("win", "lose")),
            default=1e9,
        )
        return tuple(
            (a, min(b, win - 0.3))
            for a, b in self.clock_spans
            if a < win - 0.5 and ((a > 6 and b - a > 2) or b - a > 20)
        )

    @cached_property
    def overtime(self) -> Span | None:
        end = self._play_spans[-1][1]
        # 延長中も時計が読めている録画では、終わりの位置で見分ける
        return next(
            (
                o
                for o in self.overtime_spans
                if o[0] > end - 2 or o[1] > end - 3
            ),
            None,
        )

    @cached_property
    def play(self) -> Span:
        """試合中の区間。途中の途切れはマップ表示。"""
        start, end = self._play_spans[0][0], self._play_spans[-1][1]
        return (
            (start, max(end, self.overtime[1]))
            if self.overtime
            else (
                start,
                end,
            )
        )

    @cached_property
    def regular_end(self) -> float:
        end = self._play_spans[-1][1]
        return min(end, self.overtime[0]) if self.overtime else end

    @property
    def is_playable(self) -> bool:
        """試合中の区間を読めているか。"""
        return bool(self._play_spans)

    def steps(self, side: Side) -> tuple[CountStep, ...]:
        return self.count_us if side == "us" else self.count_them

    @staticmethod
    def _at(steps: tuple[CountStep, ...], t: float) -> int:
        index = bisect_right(steps, t, key=attrgetter("t"))
        return steps[max(0, index - 1)].value

    def count(self, side: Side, t: float) -> int:
        return self._at(self.steps(side), t)

    def penalty(self, t: float) -> int:
        return self._at(self.penalty_us, t) if self.penalty_us else 0

    def sign(self, t: float) -> int:
        """画面の「リード！」札の側。+1 自チーム / -1 相手 / 0 まだ無し。"""
        if not self.has_count:
            return next((s.value for s in reversed(self.sway) if s.t <= t), 0)
        last = next(
            (
                e.kind
                for e in reversed(self.swings)
                if e.kind in ("lead", "lost") and e.t <= t
            ),
            None,
        )
        return 0 if last is None else 1 if last == "lead" else -1

    def diff(self, t: float) -> int | None:
        """正なら自チームがリード。札と数字が食い違い読めない間は None。"""
        them = self.count("them", t)
        d = them - self.count("us", t)
        side = self.sign(t)
        if side == 0 or d * side > 0 or (d == 0 and side < 0 and them < 100):
            return d
        if side > 0:  # 札は数字より数コマ遅れて出る
            return max(1, d)
        return 0 if them < 100 else None

    def need(self, t: float) -> int | None:
        """逆転までに進めるカウント。先に消化するペナルティも足す。"""
        d = self.diff(t)
        return None if d is None else 1 - d + self.penalty(t)

    def _behind_since(self, t: float) -> float:
        return max(
            (e.t for e in self.swings if e.kind == "lost" and e.t <= t),
            default=1e9,
        )

    def farthest_need(self, t: float) -> int:
        """直近の負け越しで、逆転までがいちばん遠かったときの値。"""
        t0 = self._behind_since(t)
        ts = [
            t0,
            *(
                s.t
                for steps in (self.count_us, self.count_them, self.penalty_us)
                for s in steps
                if t0 <= s.t <= t
            ),
        ]
        return max((self.need(a) or 0 for a in ts if a <= t), default=0)

    def worst_deficit(self, t: float) -> int:
        """直近の負け越しで開いた最大差。"""
        t0 = self._behind_since(t)
        ts = [
            t0,
            *(
                s.t
                for steps in (self.count_us, self.count_them)
                for s in steps
                if t0 <= s.t <= t
            ),
        ]
        return max((-(self.diff(a) or 0) for a in ts if a <= t), default=0)

    @cached_property
    def own_knockouts(self) -> tuple[Span, ...]:
        """(やられた時刻, 復活した時刻)。

        復活は、やられた後に左下の「カモン」が最初に見えた時刻。復活してすぐ
        マップを開くと画面の隠れは続くので、隠れの終わりより早ければこちらを
        使う。見えないときは隠れの終わりまで。
        """
        out: dict[float, float] = {}
        for death in self.deaths:
            hidden = next(
                (b for a, b in self.hide if a - 1 <= death.t <= b), None
            )
            if hidden is None:
                continue
            revived = next(
                (a for a, _ in self.alive_labels if a > death.t + 1.0), hidden
            )
            end = min(hidden, revived, self.play[1])
            if end - death.t > 1.5:  # 試合終了間際の死は出さない
                out.setdefault(end, death.t)
        return tuple((a, b) for b, a in out.items())
