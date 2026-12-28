"""コマごとの読みを、時刻つきの出来事にまとめる。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np

from splat_replay.domain.models.match_reading import (
    Notice,
    Span,
    SpecialCharge,
    SquadState,
)

from ..errors import DecorationError
from .hud import RATE, HudFrame

_FEED_LIFE = 5.0  # 撃破の通知は、出てからちょうど5秒で消える


@dataclass(frozen=True)
class Clock:
    zero: float  # 0:00 になる時刻
    total: int
    start: float
    agree: float  # 1秒ずつ減る関係に合う読みの割合


def _spans(on: Sequence[bool], join: float, least: float) -> list[Span]:
    out: list[list[int]] = []
    for i, v in enumerate(on):
        if v and out and i - out[-1][1] <= join * RATE:
            out[-1][1] = i
        elif v:
            out.append([i, i])
    return [
        (a / RATE, (b + 1) / RATE)
        for a, b in out
        if (b - a + 1) / RATE >= least
    ]


def fit_clock(frames: Sequence[HudFrame]) -> Clock:
    """動画の時刻と残り秒の対応。両者の和は一定なので、その中央から出す。"""
    read = [
        (i / RATE, f.clock)
        for i, f in enumerate(frames)
        if f.clock is not None
    ]
    values = [r for _, r in read]
    steady = [r for r in set(values) if values.count(r) >= 3]
    if len(read) < 50 or not steady:
        raise DecorationError("時計を読めません")
    total = max(steady)
    s = np.array([t + r for t, r in read if r < total])
    if not len(s):
        raise DecorationError("時計が動いていません")
    good = s[np.abs(s - float(np.median(s))) < 1.0]
    # 表示 r は残り r〜r+1 秒
    zero = float(good.min() + good.max()) / 2 + 0.5
    return Clock(
        round(zero, 2),
        total,
        round(zero - total, 2),
        round(len(good) / len(s), 4),
    )


def map_spans(frames: Sequence[HudFrame]) -> list[Span]:
    return _spans([f.map for f in frames], 0.5, 0.2)


def overtime_spans(frames: Sequence[HudFrame], clock: Clock) -> list[Span]:
    return [
        s
        for s in _spans([f.overtime for f in frames], 6.0, 0.6)
        if clock.zero - 1.5 < s[0] < clock.zero + 3
    ]


def gauge_readings(frames: Sequence[HudFrame]) -> list[tuple[float, float]]:
    return [
        (i / RATE, f.gauge)
        for i, f in enumerate(frames)
        if f.gauge is not None
    ]


def own_deaths(
    frames: Sequence[HudFrame], maps: Sequence[Span], begin: float
) -> list[Span]:
    """自分のデス。やられている間にマップを開いて途切れた分は1回と数える。"""
    out: list[Span] = []
    for a, b in _spans([f.dead for f in frames], 0.7, 0.2):
        if a < begin:
            continue
        if out:
            start, end = out[-1]
            covered = sum(max(0.0, min(y, a) - max(x, end)) for x, y in maps)
            blink = a - end < 1.5
            on_map = a - end < 9 and a - start < 11
            if blink or (on_map and covered > 0.7 * (a - end)):
                out[-1] = (start, b)
                continue
        out.append((a, b))
    return out


def own_specials(
    gauge: Sequence[tuple[float, float]],
    deaths: Sequence[Span],
    begin: float,
    end: float,
) -> list[SpecialCharge]:
    """満タンの区間と終わり方。倒れている間は区間に入れない。

    倒れている間はゲージが満タンのまま残り、ふつうは復活で減る。cut は、
    発動の途中で倒されてゲージが流れきらなかったもの。
    """
    charges = _full_spans(gauge, deaths, begin, end)
    return [p for c in charges for p in _without_deaths(c, gauge, deaths)]


def _without_deaths(
    charge: SpecialCharge,
    gauge: Sequence[tuple[float, float]],
    deaths: Sequence[Span],
) -> list[SpecialCharge]:
    """倒れた所で区間を切る。復活後も満タンと読めたら、そこから続ける。"""
    out: list[SpecialCharge] = []
    rest = charge
    for down, until in deaths:
        if not rest.full < down < rest.end:
            continue
        again = next(
            (t for t, v in gauge if until <= t < rest.end and v >= 0.97),
            None,
        )
        if again is None:
            return [*out, replace(rest, end=down, how="death", cut=False)]
        out.append(replace(rest, end=down, how="down", cut=False))
        rest = replace(rest, full=again, resumed=True)
    return [*out, rest]


def _full_spans(
    gauge: Sequence[tuple[float, float]],
    deaths: Sequence[Span],
    begin: float,
    end: float,
) -> list[SpecialCharge]:
    """ゲージが満タンだった区間。倒れている間もつなげて返す。"""
    seq = [(t, v) for t, v in gauge if begin <= t < end]
    out: list[SpecialCharge] = []
    since: float | None = None
    last = 0.0
    for q, (t, v) in enumerate(seq):
        if v >= 0.97:
            since, last = t if since is None else since, t
            continue
        if since is None or sum(w < 0.97 for _, w in seq[q : q + 3]) < 2:
            continue
        low = min(w for a, w in seq[q : q + 14] if a - t < 2.4)
        kept = any(
            a <= last + 0.15 and a > since - 8 and b > last - 1.5
            for a, b in deaths
        ) or any(last < a < t - 0.8 for a, _ in deaths)
        if kept:
            out.append(SpecialCharge(since, t, "death"))
        else:
            out.append(SpecialCharge(since, t, "use", low >= 0.16))
        since = None
    if since is not None:
        out.append(SpecialCharge(since, seq[-1][0], "end"))
    return out


def own_kills(
    frames: Sequence[HudFrame],
) -> list[tuple[float, tuple[int, tuple[int, int]] | None]]:
    """撃破の時刻と、相手の名前が見えたコマ番号と位置。

    隠れて見え直しても、5秒以内なら同じ通知とみなす。
    """
    times: list[float] = []
    for i, (now, after) in enumerate(zip(frames, frames[1:])):
        t = i / RATE
        live = sum(t < k + _FEED_LIFE + 0.25 for k in times)
        times += [t] * (min(len(now.feed), len(after.feed)) - live)
    return [
        (t, _name_spot(frames, round(t * RATE), times[j + 1 :]))
        for j, t in enumerate(times)
    ]


def _name_spot(
    frames: Sequence[HudFrame], first: int, later: Sequence[float]
) -> tuple[int, tuple[int, int]] | None:
    """名前を読むコマ。後から出た通知の数だけ、上の段に上がっている。"""
    for i in (*range(first + 3, min(len(frames), first + 22)), first + 2):
        ages = [i - t * RATE for t in later]
        if i >= len(frames) or any(0 <= a < 3 for a in ages):
            continue
        above = sum(a >= 3 for a in ages)
        feed = frames[i].feed
        spot = feed[above] if above < len(feed) else None
        if spot is not None:
            return i, spot
    return None


def notices(frames: Sequence[HudFrame]) -> list[Notice]:
    out: list[Notice] = []
    last: dict[str, float] = {}
    for i, (now, after) in enumerate(zip(frames, frames[1:])):
        text, t = now.notice, i / RATE
        if text and after.notice == text:
            if t - last.get(text, -9) > 1.0:
                out.append(Notice(t, text))
            last[text] = t
    return out


def _falls(
    squad: Sequence[SquadState],
) -> list[list[Span]]:
    """味方の枠ごとの、(最後に立っていた時刻, 倒れているのを見た時刻)。"""
    out: list[list[Span]] = [[], [], [], []]
    alive: list[float | None] = [None] * 4
    down = [False] * 4
    for j, state in enumerate(squad):
        if not state.us:
            continue
        until = squad[j + 1].t if j + 1 < len(squad) else state.t
        for s in range(4):
            if state.us[s] != "x":
                alive[s], down[s] = until, False
                continue
            stood = alive[s]
            if not down[s] and stood is not None:
                out[s].append((stood, state.t))
            down[s] = True
    return out


def squad_is_reliable(
    squad: Sequence[SquadState],
    gauge: Sequence[tuple[float, float]],
    deaths: Sequence[Span],
    begin: float,
) -> bool:
    """自分の枠の光り方が、右上のゲージとそろうか。

    そろわない試合では、編成アイコンの読みを使わない。
    """
    sampled = gauge
    rate: list[float] = []
    for s in range(4):
        ok = n = j = 0
        for t, v in sampled:
            while j + 1 < len(squad) and squad[j + 1].t <= t:
                j += 1
            now = squad[j].us if squad else None
            if t > begin and now and now[s] != "x":
                n += 1
                ok += (now[s] == "S") == (v >= 0.97)
        rate.append(ok / max(1, n))
    top = sorted(rate, reverse=True)
    if top[0] >= 0.9 and top[0] - top[1] >= 0.07:
        return round(top[0], 2) >= 0.9
    falls = [[(x, y) for x, y in f if y >= begin] for f in _falls(squad)]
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
        return False
    return round(rate[match.index(order[0])], 2) >= 0.9
