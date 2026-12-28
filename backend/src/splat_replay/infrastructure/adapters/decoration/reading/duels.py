"""編成アイコンと撃破通知を突き合わせ、自分の枠と、倒した相手の枠を決める。"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import permutations

import numpy as np

from splat_replay.domain.models.match_reading import Side, Span, SquadState

from .matching import Array


def _falls(squad: Sequence[SquadState], side: Side) -> list[list[Span]]:
    """枠ごとの、(最後に立っていた時刻, 倒れているのを見た時刻)。"""
    out: list[list[Span]] = [[], [], [], []]
    alive: list[float | None] = [None] * 4
    down = [False] * 4
    for j, state in enumerate(squad):
        team = state.us if side == "us" else state.them
        if not team:
            continue
        until = squad[j + 1].t if j + 1 < len(squad) else state.t
        for s in range(4):
            if team[s] != "x":
                alive[s], down[s] = until, False
                continue
            stood = alive[s]
            if not down[s] and stood is not None:
                out[s].append((stood, state.t))
            down[s] = True
    return out


def own_slot(
    squad: Sequence[SquadState],
    gauge: Sequence[tuple[float, float]],
    deaths: Sequence[Span],
    begin: float,
) -> int | None:
    """アイコンの光り方が右上のゲージと最もそろう枠。僅差ならデスで決める。"""
    rate: list[float] = []
    for s in range(4):
        ok = n = j = 0
        for t, v in gauge:
            while j + 1 < len(squad) and squad[j + 1].t <= t:
                j += 1
            now = squad[j].us if squad else None
            if t > begin and now and now[s] != "x":
                n += 1
                ok += (now[s] == "S") == (v >= 0.97)
        rate.append(ok / max(1, n))
    top = sorted(rate, reverse=True)
    if top[0] >= 0.9 and top[0] - top[1] >= 0.07:
        return rate.index(top[0])
    falls = [
        [(x, y) for x, y in own if y >= begin] for own in _falls(squad, "us")
    ]
    match = [
        sum(
            any(a - 0.8 <= d <= b + 1.2 and b - a < 8 for a, b in own)
            for d, _ in deaths
        )
        - sum(
            not any(x - 1.2 <= d <= y + 1.2 for d, _ in deaths) for x, y in own
        )
        for own in falls
    ]
    order = sorted(match, reverse=True)
    if order[0] <= 0 or order[0] - order[1] < 2:
        return None
    return match.index(order[0])


def _overlap(a: Array, b: Array) -> float:
    x, y = np.asarray(a, bool), np.asarray(b, bool)
    return float((x & y).sum() / max(1, (x | y).sum()))


def _group(names: Sequence[Array | None]) -> list[int]:
    """同じ名前の画像をまとめる。見えなかったものは -1。"""
    kinds: list[Array] = []
    out: list[int] = []
    for m in names:
        if m is None:
            out.append(-1)
            continue
        near = [
            max(
                _overlap(np.roll(np.roll(m, dx, 1), dy, 0), k)
                for dx in (-1, 0, 1)
                for dy in (-1, 0, 1)
            )
            for k in kinds
        ]
        if near and max(near) > 0.6:
            out.append(int(np.argmax(near)))
        else:
            kinds.append(m)
            out.append(len(kinds) - 1)
    return out


def victims(
    kills: Sequence[float],
    names: Sequence[Array | None],
    squad: Sequence[SquadState],
) -> list[int | None]:
    """撃破ごとの相手の枠。決めきれないものは None。

    名前の組と枠の対応は、倒れた時刻が最もそろう割り当てにする。
    """
    groups = _group(names)
    n = max(groups, default=-1) + 1
    unknown: list[int | None] = [None] * len(kills)
    if not 1 <= n <= 4:
        return unknown
    falls = _falls(squad, "them")
    hit = [
        [
            sum(
                any(a - 0.9 <= t <= b + 0.9 and b - a < 8 for a, b in fall)
                for t, g in zip(kills, groups, strict=True)
                if g == q
            )
            for fall in falls
        ]
        for q in range(n)
    ]
    ranked = sorted(
        (
            (sum(hit[q][p[q]] for q in range(n)), p)
            for p in permutations(range(4), n)
        ),
        reverse=True,
    )
    most, best = ranked[0]
    slots: list[int | None] = []
    for q in range(n):  # 半分以上でそろい、ほかの枠より明らかに多い組だけ
        h, of = hit[q][best[q]], groups.count(q)
        rest = max(hit[q][s] for s in range(4) if s != best[q])
        same = all(p[q] == best[q] for v, p in ranked if v == most)
        sure = (h * 2 >= of and h > rest) or (h == of and h == rest and same)
        slots.append(best[q] if sure else None)
    left = [q for q in range(n) if slots[q] is None]
    if n == 4 and len(left) == 1:  # 残り1人は消去法で決まる
        slots[left[0]] = ({0, 1, 2, 3} - set(slots)).pop()
    return [slots[g] if g >= 0 else None for g in groups]
