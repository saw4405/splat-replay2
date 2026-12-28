"""山場（逆転・相手の全員撃破・延長の決着）を選び、強さと見出しを決める規則。"""

from __future__ import annotations

import math
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from operator import attrgetter
from typing import Literal

from splat_replay.domain.models.match_reading import (
    MatchEvent,
    MatchReading,
    Span,
    SquadState,
    Wipeout,
    clamp,
)

ClimaxKind = Literal["lead", "lost", "wipe", "finish"]
# 延長の表示が終わってから「カウントリードした！」が出るまで
_FINISH_LAG = 0.2
_CHASE = 10  # 逆転までこのカウント以内を「あと少し」とみなす
_MOVING = 2.4  # この秒数カウントが進まなければ、止まったとみなす


@dataclass(frozen=True)
class Climax:
    t: float
    kind: ClimaxKind
    power: float  # 強さ 0〜1
    rows: tuple[str, str]  # 見出しの2行


def wipeouts(
    times: Sequence[float], squad: Sequence[SquadState]
) -> tuple[Wipeout, ...]:
    """相手の全員撃破に、立っていた味方の人数と、かかった秒数を添える。

    squad を使えない試合（空）では、出来事だけを採る。
    """
    rows = [s for s in squad if s.us is not None and s.them is not None]
    out = []
    for t in times:
        i = next((i for i, s in enumerate(rows) if abs(s.t - t) < 0.02), None)
        if i is None:
            out.append(Wipeout(t, None, None))
            continue
        allies = 4 - (rows[i].us or "").count("x")
        out.append(Wipeout(t, allies, _taken(rows, i)))
    return tuple(out)


def _taken(rows: Sequence[SquadState], index: int) -> float | None:
    """さかのぼって、人数が増える方向へ戻れる範囲だけで秒数を求める。"""
    down = 4
    first = rows[index].t
    for i in range(index, -1, -1):
        n = (rows[i].them or "").count("x")
        if n > down:
            return None
        if n < down:
            first, down = rows[i + 1].t, n
        if n == 0:
            return round(rows[index].t - first, 2)
    return None


class ClimaxPlan:
    """1試合分の山場。"""

    def __init__(self, match: MatchReading) -> None:
        self.match = match

    @cached_property
    def finish(self) -> Span | None:
        """延長で追いついて、そのまま勝った決着の（始まり, 終わり）。

        札が切り替わる前に試合が終わるので、逆転の出来事としては残らない。
        """
        m = self.match
        end = m.finish
        if (
            end is None
            or end.kind != "win"
            or m.overtime is None
            or not m.has_count
            or m.sign(end.t - 0.1) >= 0
        ):
            return None
        # 画面は勝敗の記録より最大0.03秒早く切り替わる
        return m.overtime[1] + _FINISH_LAG, end.t - 0.05

    @cached_property
    def wipes(self) -> tuple[Wipeout, ...]:
        """延長の決着と重なる全員撃破は、決着の演出に任せる。"""
        f = self.finish
        return tuple(
            w for w in self.match.wipeouts if f is None or w.t <= f[0] - 1.0
        )

    @cached_property
    def moments(self) -> tuple[MatchEvent, ...]:
        """ソマルが反応する出来事。形勢・勝敗の変わり目と全員撃破。"""
        found = [
            *self.match.swings,
            *(MatchEvent(w.t, "wipe") for w in self.wipes),
        ]
        return tuple(sorted(found, key=lambda e: e.t))

    @cached_property
    def climaxes(self) -> tuple[Climax, ...]:
        """決着を除く山場。時刻順。"""
        out = [
            Climax(e.t, e.kind, self.power(e), self._turn_rows(e))
            for e in self.match.swings
            if e.kind in ("lead", "lost")
        ]
        out += [
            Climax(w.t, "wipe", _wipe_power(w), _wipe_rows(w))
            for w in self.wipes
        ]
        return tuple(sorted(out, key=lambda c: c.t))

    @cached_property
    def closing(self) -> Climax | None:
        if self.finish is None:
            return None
        t = self.finish[0]
        worst = self.match.worst_deficit(t)
        power = clamp(0.4 + 0.6 * min(1, worst / 50) ** 0.8)
        return Climax(t, "finish", power, ("延長で", "逆転！"))

    def power(self, event: MatchEvent) -> float:
        """出来事の強さ。逆転は、ひっくり返した差と、終盤かどうかで決める。"""
        if event.kind == "wipe":
            return next(
                (_wipe_power(w) for w in self.wipes if w.t == event.t), 0.6
            )
        if event.kind not in ("lead", "lost"):
            return 0.7 if event.kind in ("ahead", "pinch") else 1.0
        turned = self._turned(event)
        late = 0.15 if event.t > self.match.over - 60 else 0.0
        share = 1.0 if event.kind == "lead" else 0.8
        return clamp((0.15 + 0.7 * min(1, turned / 50) ** 0.8 + late) * share)

    def _turned(self, event: MatchEvent) -> int:
        """ひっくり返した（された）差。"""
        m, t = self.match, event.t
        if event.kind == "lead":
            return m.worst_deficit(t - 0.05)
        since = max(
            (e.t for e in m.swings if e.kind == "lead" and e.t < t),
            default=1e9,
        )
        times = [
            since,
            *(
                s.t
                for steps in (m.count_us, m.count_them)
                for s in steps
                if since <= s.t < t
            ),
        ]
        return max((m.diff(a) or 0 for a in times if a < t), default=0)

    def _turn_rows(self, event: MatchEvent) -> tuple[str, str]:
        turned = self._turned(event)
        if event.kind == "lead":
            return (
                (f"{turned}差を", "逆転！")
                if turned
                else ("さきに", "リード！")
            )
        return (
            (f"{turned}差から", "逆転された")
            if turned
            else ("相手が", "先にリード")
        )

    def three_down_since(self, t: float) -> float | None:
        """相手が3人倒れているなら、そうなった時刻。"""
        squad = self.match.squad
        i = bisect_right(squad, t, key=attrgetter("t")) - 1

        def down(index: int) -> int:
            return (squad[index].them or "").count("x")

        if i < 0 or down(i) != 3:
            return None
        while i and down(i - 1) == 3:
            i -= 1
        # 全員撃破のあと、1人戻ってきただけなら数えない
        return None if i and down(i - 1) == 4 else squad[i].t

    def chase(self, t: float) -> float:
        """逆転まであと少しを追っている度合い 0〜1。止まったら引く。"""
        m = self.match
        if not m.has_count or m.sign(t) >= 0:
            return 0.0
        total = 0.0
        for i in range(6):  # 0.3秒でならす
            at = t - i * 0.05
            need = m.need(at)
            moving = any(at - _MOVING < s.t <= at for s in m.count_us[1:])
            if need is not None and need <= _CHASE and moving:
                total += clamp((_CHASE + 1 - need) / _CHASE) / 6
        return total


def _wipe_power(w: Wipeout) -> float:
    return 0.6 if w.allies is None else 0.4 + 0.15 * w.allies


def _wipe_rows(w: Wipeout) -> tuple[str, str]:
    if w.seconds is None or w.seconds > 5.05:
        return "相手を", "全員撃破！"
    return f"{max(1, math.ceil(w.seconds - 0.05))}秒で", "全員撃破！"
