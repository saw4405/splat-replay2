"""試合の読み取り結果から、実況の句と話す時刻を決める規則。

- 出来事より前には話さない。同時に話すのは1句。優先度の高い句から置く
- 画面を離れている間（デス・マップ）は話し始めない
- 言い回しは、試合をまたいで最近使っていないものから選ぶ
- 場面を選ぶ言い回しは、条件を満たすときだけ使う。読めない値では使わない
- 生存人数とスペシャル満タンは、話し終わるまで成り立つときだけ言う
"""

from __future__ import annotations

import math
import random
import zlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from splat_replay.domain.models.match_reading import (
    MatchReading,
    Side,
)

Bounds = tuple[float | None, float | None]
Condition = Mapping[str, Bounds]
Facts = Mapping[str, float | tuple[int, int] | None]

GAP = 0.15  # 句と句の最小の間
QUIET = 14.0  # これより長く黙ったら、つなぎを1句置く
REST = 24.0  # 同じ種類の句（撃破を除く）を続けて言わない間隔
LONGEST_LINE = 3.2  # いちばん長い句でも話し終える秒数


@dataclass(frozen=True)
class CueRule:
    priority: float
    delay: float  # 出来事からの遅れ
    slack: float  # 待てる秒数


CUES: Mapping[str, CueRule] = {
    "win": CueRule(10, 0.35, 0.5),
    "win_rev": CueRule(10, 0.35, 0.5),
    "lose": CueRule(10, 0.6, 0.5),
    "reverse_big": CueRule(9, 0.12, 0.3),
    "reverse": CueRule(9, 0.12, 0.3),
    "lost": CueRule(9, 0.4, 0.8),
    "first_lead": CueRule(8, 0.3, 0.8),
    "first_lost": CueRule(8, 0.4, 0.8),
    "first_lead20": CueRule(8.5, 0.3, 0.8),
    "first_lost20": CueRule(8.5, 0.4, 0.8),
    "ot_lead": CueRule(8, 0.3, 1.0),
    "ot_behind": CueRule(8, 0.3, 1.0),
    "sec10": CueRule(7, 0.1, 0.5),
    "ko_us": CueRule(7, 0.1, 0.8),
    "ko_them": CueRule(7, 0.1, 0.8),
    "near5": CueRule(7, 0.02, 0.15),
    "near10": CueRule(7, 0.02, 0.2),
    "min1": CueRule(6, 0.1, 1.2),
    "start": CueRule(8, 0.9, 6.0),
    "kill": CueRule(5, 1.0, 0.6),
    "closing": CueRule(4, 0.0, 0.5),
    "shrink": CueRule(4, 0.0, 1.0),
    "push_them": CueRule(4, 0.0, 1.0),
    "gate_them": CueRule(4, 0.3, 0.8),
    "gate_us": CueRule(4, 0.3, 0.8),
    "lead20": CueRule(3, 0.2, 2.0),
    "lead40": CueRule(3, 0.2, 2.0),
    "back": CueRule(2, 0.5, 0.5),
    "wipe": CueRule(8, 0.2, 1.5),
    "adv": CueRule(4, 0.2, 2.5),
    "few": CueRule(5, 0.3, 2.5),
    "sp_us": CueRule(3, 0.4, 3.0),
    "sp_them": CueRule(4, 0.4, 3.0),
    "get_us": CueRule(3, 0.3, 1.0),
    "get_them": CueRule(3, 0.3, 1.0),
    "stop_us": CueRule(3, 0.3, 1.0),
    "stop_them": CueRule(3, 0.3, 1.0),
    "pass_us": CueRule(5, 0.3, 1.2),
    "pass_them": CueRule(5, 0.3, 1.2),
    "wall_us": CueRule(7, 0.2, 1.5),
    "wall_them": CueRule(7, 0.2, 1.5),
    "ahead": CueRule(8, 0.3, 1.5),
    "pinch": CueRule(8, 0.3, 1.5),
    "sp_me": CueRule(4, 0.4, 2.5),
    "sp_go": CueRule(6, 0.2, 0.8),
    "multi": CueRule(6, 1.0, 1.0),
    "sp_lost": CueRule(5, 0.5, 1.5),
    "away_them": CueRule(5, 0.3, 2.0),
    "away_us": CueRule(5, 0.3, 2.0),
    "wiped": CueRule(6, 0.4, 1.5),
    "back_sp": CueRule(4, 0.5, 1.5),
    "alive": CueRule(2, 0.2, 5.0),
}
RESULT_CUES = frozenset({"win", "win_rev", "lose"})
# 復帰のとき、どれか1つだけ言う
RETURN_CUES = frozenset(
    {"back", "sp_lost", "wiped", "back_sp", "away_them", "away_us"}
)
# よく起こるので、REST より間を空ける種類
RARE_CUES: Mapping[str, float] = {
    "get_us": 32.0,
    "get_them": 32.0,
    "stop_us": 32.0,
    "stop_them": 32.0,
    "alive": 100.0,
    "sp_me": 40.0,
}
# 編成の状況を言う種類と、話し始めから終わりまで満たすべきこと
SQUAD_CUES: Mapping[str, Condition] = {
    "wipe": {"them": (0, 0)},
    "adv": {"them": (1, 2), "edge": (2, None)},
    "few": {"us": (1, 2), "edge": (None, -2)},
    "sp_us": {"sp_us": (2, None), "us": (3, None)},
    "sp_them": {"sp_them": (2, None)},
}
SPACED_CUES = (
    frozenset(
        {
            "closing",
            "shrink",
            "push_them",
            "gate_us",
            "gate_them",
            "near10",
            "near5",
            "pass_us",
            "pass_them",
            "wall_us",
            "wall_them",
            "sp_go",
            "multi",
        }
    )
    | RETURN_CUES
    | frozenset(RARE_CUES)
    | frozenset(SQUAD_CUES)
)
# 通知の文の始まり → 種類。した／された で、どちらに有利かが決まる
NOTICE_CUES: Mapping[str, Mapping[str, str]] = {
    "yagura": {
        "ガチヤグラをうばった": "get_us",
        "ガチヤグラをうばわれた": "get_them",
        "ガチヤグラをもどした": "stop_us",
        "ガチヤグラをもどされた": "stop_them",
    },
    "hoko": {
        "ガチホコをうばった": "get_us",
        "ガチホコをうばわれた": "get_them",
        "ガチホコを防いだ": "stop_us",
        "ガチホコを失った": "stop_them",
        "カンモンを突破した": "pass_us",
        "カンモンを突破された": "pass_them",
    },
    "area": {
        "ガチエリア確保した": "get_us",
        "ガチエリア確保された": "get_them",
        "カウントストップした": "stop_us",
        "カウントストップされた": "stop_them",
    },
    "asari": {
        "バリアをこわした": "wall_us",
        "バリアをこわされた": "wall_them",
        "バリアをもどした": "stop_us",
        "バリアをもどされた": "stop_them",
    },
}
_GATE_TAILS = {
    "到着した": "gate_us",
    "到着された": "gate_them",
    "突破した": "pass_us",
    "突破された": "pass_them",
}
# すぐ後に起きると、言うことがひっくり返る組
_UNDONE_BY = {
    "get_us": ("get_them", "stop_them"),
    "get_them": ("get_us", "stop_us"),
    "stop_us": ("get_them",),
    "stop_them": ("get_us",),
    "wall_us": ("stop_them",),
    "wall_them": ("stop_us",),
}


@dataclass(frozen=True)
class VoiceLine:
    """録音済みの1句。conditions はどれか1つを満たせばよい（空は無条件）。"""

    name: str
    cue: str
    text: str
    seconds: float
    rules: frozenset[str] | None = None
    conditions: tuple[Condition, ...] = ()


@dataclass(frozen=True)
class SpokenLine:
    """話す時刻と句。"""

    t: float
    cue: str
    line: VoiceLine

    @property
    def end(self) -> float:
        return self.t + self.line.seconds


@dataclass
class _Slot:
    """句を選ぶ前の、場所だけ決まった状態。"""

    t: float
    cue: str
    seconds: float
    since: float
    candidates: list[VoiceLine] = field(default_factory=list)


def _steps(start: float, stop: float, step: float) -> list[float]:
    delta = (start + step) - start
    count = max(0, math.ceil((stop - start) / step))
    return [
        start + i * delta if i != 1 else start + step for i in range(count)
    ]


def _crossed(
    test: Callable[[float], bool], start: float, stop: float
) -> list[float]:
    """test が偽から真に変わる時刻。"""
    out: list[float] = []
    before: bool | None = None
    for t in _steps(start, stop, 0.05):
        now = test(t)
        if now and before is False:
            out.append(t)
        before = now
    return out


def satisfies(conditions: Sequence[Condition], facts: Facts) -> bool:
    """条件のどれか1つを満たすか。読めない値を使う条件は満たさない。"""
    return not conditions or any(_meets(c, facts) for c in conditions)


def _meets(condition: Condition, facts: Facts) -> bool:
    for key, (low, high) in condition.items():
        value = facts.get(key)
        if value is None:
            return False
        least, most = value if isinstance(value, tuple) else (value, value)
        if (low is not None and least < low) or (
            high is not None and most > high
        ):
            return False
    return True


def people(match: MatchReading, t: float) -> dict[str, tuple[int, int] | None]:
    """話し終わるまでの、生存人数と満タン人数の (最少, 最多)。

    読めない間が挟まれば None。
    """
    live: list[tuple[int, int, int, int, int]] = []
    readable = True
    for i, state in enumerate(match.squad):
        until = match.squad[i + 1].t if i + 1 < len(match.squad) else 1e9
        if not (state.t < t + LONGEST_LINE and until > t):
            continue
        if state.us is None or state.them is None:
            readable = False
            break
        us, them = 4 - state.us.count("x"), 4 - state.them.count("x")
        live.append(
            (us, them, us - them, state.us.count("S"), state.them.count("S"))
        )
    keys = ("us", "them", "edge", "sp_us", "sp_them")
    if not live or not readable:
        return dict.fromkeys(keys)
    return {
        key: (min(values), max(values))
        for key, values in zip(keys, zip(*live, strict=True), strict=True)
    }


def pushed(match: MatchReading, t: float) -> int:
    """直近5秒に相手のカウントが動いた回数。

    数字が重なって読めず、後からまとめて飛んだ分は数えない。
    """
    return sum(t - 5 < s.t <= t for s in match.count_them[1:])


def facts_at(
    match: MatchReading, t: float
) -> dict[str, float | tuple[int, int] | None]:
    """その時刻に、読み取りから確かに言えること。読めないものは None。"""
    u = min(t, match.finish.t - 0.05) if match.finish else t
    sign = match.sign(u)
    # ナワバリの差は画面に出ない
    d = match.diff(u) if sign and match.has_count else None
    leads = [e.t for e in match.swings if e.kind == "lead" and e.t <= t]
    worst = max(
        (
            -(match.diff(s.t) or 0)
            for steps in (match.count_us, match.count_them)
            for s in steps
            if match.zero <= s.t <= u and match.sign(s.t) < 0
        ),
        default=0,
    )
    recent = [g for g in match.multi_kills if 0 <= t - max(g) < 3]

    def drop(side: Side, seconds: float) -> int:
        return match.count(side, u - seconds) - match.count(side, u)

    return {
        "side": sign,
        "gap": None if d is None else abs(d),
        "need": match.need(u) if d is not None and sign < 0 else None,
        "worst": worst,
        "led": float(any(a < t - 0.5 for a in leads)),
        "since": t - leads[-1] if leads else None,
        "left": match.over - t,
        "ko": None if match.knockout is None else float(match.knockout),
        "burst": drop("us", 20),
        "ours": drop("us", 8),
        "theirs": drop("them", 8),
        "multi": len(max(recent, key=max, default=())) or None,
        "nth": sum(a <= t for a in match.strikes),
    } | people(match, t)


def _notice_cues(match: MatchReading) -> list[tuple[float, str]]:
    turns = [e.t for e in match.swings if e.kind in ("lead", "lost")]
    got = sorted(
        (n.t, cue)
        for n in match.notices
        for head, cue in NOTICE_CUES.get(match.rule, {}).items()
        if n.text.startswith(head)
    )
    out: list[tuple[float, str]] = []
    for t, cue in got:
        undone = any(
            t < a < t + 3 and other in _UNDONE_BY.get(cue, ())
            for a, other in got
        )
        # 先制・逆転の句と同じことを言わない
        repeated = cue in ("get_us", "get_them") and any(
            -3 < t - a < 6 for a in turns
        )
        if not undone and not repeated:
            out.append((t, cue))
    if match.rule == "yagura":  # 「第1カンモン」のように番号が付く
        out += [
            (n.t, cue)
            for n in match.notices
            for tail, cue in _GATE_TAILS.items()
            if "カンモン" in n.text and n.text.endswith(tail)
        ]
    return out


def _own_cues(match: MatchReading) -> list[tuple[float, str]]:
    """自分のスペシャル・デス・連続撃破から分かる出来事。"""
    out: list[tuple[float, str]] = []
    for s in match.specials:
        if s.full and s.end - s.full > 4 and not s.cut and not s.resumed:
            out.append((s.full, "sp_me"))
        if s.how == "use":
            out.append((s.end, "sp_go"))
    out += [(max(g), "multi") for g in match.multi_kills]
    # デス → 画面に戻る時刻
    ends = {
        d.t: next((b for a, b in match.hide if a - 1 <= d.t <= b), None)
        for d in match.deaths
    }
    for d in match.deaths:
        end = ends[d.t]
        if end is None:
            continue
        if any(
            s.how == "death" and abs(s.end - d.t) < 1.5 and s.end - s.full > 2
            for s in match.specials
        ):
            out.append((end, "sp_lost"))
        if any(-6 < d.t - w < 9 for w in match.wiped):
            out.append((end, "wiped"))
        if d.by_special:
            out.append((end, "back_sp"))
    for w in match.while_dead:
        end = ends.get(w.t)
        if end is None or w.seen is None:
            continue
        seen = max(end, w.seen)
        # 味方が押し返している最中に「たいへん」と言わない
        if (w.them or 0) >= 10 and (people(match, seen)["edge"] or (0, 0))[
            1
        ] < 2:
            out.append((seen, "away_them"))
        if (w.us or 0) >= 10:
            out.append((seen, "away_us"))
    lives = [match.zero, *(d.until or d.t for d in match.deaths)]
    falls = [*(d.t for d in match.deaths), match.over]
    out += [
        (a + 61, "alive")
        for a, b in zip(lives, falls, strict=True)
        if b - a > 66
    ]
    return out


def _swing_cues(match: MatchReading) -> list[tuple[float, str]]:
    out: list[tuple[float, str]] = []
    turned = False
    for e in match.swings:
        before = any(
            q.kind in ("lead", "lost") and q.t < e.t for q in match.swings
        )
        if e.kind == "lead":
            turned |= before
            big = match.worst_deficit(e.t - 0.05) >= 15
            comeback = "reverse_big" if big else "reverse"
            out.append((e.t, comeback if before else "first_lead"))
        elif e.kind == "lost":
            out.append((e.t, "lost" if before else "first_lost"))
        elif e.kind in ("ahead", "pinch"):
            out.append((e.t, e.kind))
        elif e.kind == "lose":
            out.append((e.t, "lose"))
        elif e.kind == "win":
            # 負けたまま最後の一押しで勝つと、リードの札が出る前に終わる
            turned |= match.has_count and match.sign(e.t - 0.1) < 0
            out.append((e.t, "win_rev" if turned else "win"))
    return out


def _count_cues(match: MatchReading, stop: float) -> list[tuple[float, str]]:
    zero = match.zero

    def drop(side: Side, t: float, seconds: float) -> int:
        return match.count(side, t - seconds) - match.count(side, t)

    def need(t: float) -> int:
        if match.sign(t) < 0 and match.diff(t) is not None:
            value = match.need(t)
            return 999 if value is None else value
        return 999

    def lead(t: float) -> int:
        return (match.diff(t) or 0) if match.sign(t) > 0 else 0

    out: list[tuple[float, str]] = []
    for cue, n in (("near10", 10), ("near5", 5)):
        # 一気に進むと言い終わる前に数が変わるので、そのときは言わない
        out += [
            (t, cue)
            for t in _crossed(
                lambda t, n=n: need(t) == n and drop("us", t, 3) > 0,
                zero,
                stop,
            )
            if need(t + 0.8) >= n - 3
        ]
    out += [
        (t, "closing")
        for t in _crossed(
            lambda t: (
                10 < need(t) < 900
                and need(t - 4) < 900
                and need(t - 4) - need(t) >= 6
            ),
            zero + 4,
            stop,
        )
    ]
    out += [
        (t, "shrink")
        for t in _crossed(
            lambda t: 0 < lead(t) <= 25 and lead(t - 5) - lead(t) >= 6,
            zero + 5,
            stop,
        )
    ]
    out += [
        (t, "push_them")
        for t in _crossed(
            lambda t: not 0 < lead(t) <= 25 and pushed(match, t) >= 6,
            zero + 5,
            stop,
        )
    ]
    for cue, n in (("lead20", 20), ("lead40", 40)):
        out += [
            (t, cue)
            for t in _crossed(
                lambda t, n=n: lead(t) >= n and drop("us", t, 3) > 0,
                zero,
                stop,
            )[:1]
        ]
    sides: tuple[Side, Side] = ("us", "them")
    for side in sides:
        out += [
            (t, f"ko_{side}")
            for t in _crossed(
                lambda t, side=side: match.count(side, t) == 10, zero, stop
            )
        ]
    out += _first_twenty(match, stop)
    return out


def _first_twenty(match: MatchReading, stop: float) -> list[tuple[float, str]]:
    """最初にリードした側が、そのまま先に20カウント進めた時刻。"""
    sides: tuple[Side, Side] = ("us", "them")
    hits = sorted(
        (t, side)
        for side in sides
        for t in _crossed(
            lambda t, side=side: match.count(side, t) <= 80, match.zero, stop
        )[:1]
    )
    turns = [e for e in match.swings if e.kind in ("lead", "lost")]
    if not hits or not turns:
        return []
    t, side = hits[0]
    first = turns[0].kind
    if first != ("lead" if side == "us" else "lost") or any(
        e.kind != first and e.t <= t for e in turns
    ):
        return []
    return [(t, "first_lead20" if side == "us" else "first_lost20")]


def find_cues(match: MatchReading) -> list[tuple[float, str]]:
    """話す種になる出来事。"""
    end = match.finish.t if match.finish else match.duration
    overtime = match.overtime[0] if match.overtime else None
    stop = min(end - 1, 1e9 if overtime is None else overtime, match.over)
    out: list[tuple[float, str]] = [(match.zero, "start")]
    out += _swing_cues(match)
    others = _notice_cues(match) + _own_cues(match)
    # まとめて倒したときは multi だけ
    many = [t for t, cue in others if cue == "multi"]
    out += [
        (t, "kill")
        for t in match.strikes
        if not any(-3 < t - a < 1 for a in many)
    ]
    if match.has_count:
        out += _count_cues(match, stop)
    if end > match.over - 1:
        out += [(match.over - 60, "min1"), (match.over - 10, "sec10")]
    if overtime is not None and match.has_count:
        ahead = (match.diff(overtime) or 0) > 0
        out.append((overtime, "ot_lead" if ahead else "ot_behind"))
    dead = [b for a, b in match.dead_labels if a > match.zero]
    out += [
        (b, "back")
        for a, b in match.hide
        if b < stop - 12 and any(a <= q <= b + 0.3 for q in dead)
    ]
    for cue, wanted in SQUAD_CUES.items():
        out += [
            (t, cue)
            for t in _crossed(
                lambda t, wanted=wanted: _meets(wanted, people(match, t)),
                match.zero + 1,
                end - 2,
            )
        ]
    out += [(t, cue) for t, cue in others if match.zero < t < end - 2]
    return sorted(out)


def _lull(match: MatchReading, t: float) -> str:
    """静かな間のつなぎの種類。"""
    if not match.has_count:
        return ("lull_behind", "lull_close", "lull_ahead")[match.sign(t) + 1]
    if pushed(match, t) >= 3:  # 相手が進んでいる最中に、のんきなことは言わない
        return "push_them"
    if match.sign(t) == 0:
        return "lull_none"
    d = match.diff(t)
    if d is None or d < -15:
        return "lull_behind"
    return "lull_ahead" if d > 15 else "lull_close"


def _pick(
    fits: Sequence[VoiceLine], said: Sequence[str], rng: random.Random
) -> VoiceLine:
    """最後に使ったのが古い側の3分の1（2本以上）からくじ引きする。"""
    last = {name: i for i, name in enumerate(said)}
    old = sorted(fits, key=lambda v: (last.get(v.name, -1), rng.random()))
    count = max(2, math.ceil(len(old) / 3))
    return rng.choice(old[: max(1, min(len(old) - 1, count))])


def _room_for(lines: Sequence[VoiceLine]) -> tuple[float, float]:
    """空ける長さの候補: 3本以上が入る長さ、だめなら1本だけ入る長さ。"""
    lengths = sorted(v.seconds for v in lines)
    return lengths[min(2, len(lengths) - 1)], lengths[0]


class _Planner:
    def __init__(self, match: MatchReading, bank: Sequence[VoiceLine]) -> None:
        self.match = match
        self.bank: dict[str, list[VoiceLine]] = {}
        for line in bank:
            if line.rules is None or match.rule in line.rules:
                self.bank.setdefault(line.cue, []).append(line)
        self.cues = sorted(
            find_cues(match), key=lambda c: (-CUES[c[1]].priority, c[0])
        )
        self.finish = match.finish.t if match.finish else 1e9
        self.slots: list[_Slot] = []

    def usable(self, cue: str, t: float) -> list[VoiceLine]:
        facts = facts_at(self.match, t)
        return [
            v for v in self.bank.get(cue, []) if satisfies(v.conditions, facts)
        ]

    def pool(self, cue: str, since: float, t: float) -> list[VoiceLine]:
        """since の出来事を t に言うときの候補。

        20カウントの場面には、同時の先制の句と、20差以上なら20リードの句も
        入れる。
        """
        out = self.usable(cue, t)
        if cue in ("first_lead20", "first_lost20"):
            first = cue[:-2]
            if any(k == first and abs(a - since) < 1 for a, k in self.cues):
                out += self.usable(first, t)
        if cue == "first_lead20" and (self.match.diff(t) or 0) >= 20:
            out += self.usable("lead20", t)
        return out

    def fits(self, t: float, seconds: float, cue: str) -> bool:
        # 逆転などの大事な句は、言いかけで画面を離れてもよい
        rule = CUES.get(cue)
        minor = rule is None or rule.priority < 8
        away = any(
            a - 0.1 < t < b + 0.1
            or (minor and t < b and a < t + seconds * 0.6)
            for a, b in self.match.hide
        )
        late = cue not in RESULT_CUES and t + seconds > self.finish - 0.1
        return not away and not late

    def free(self, t: float, seconds: float, cue: str) -> bool:
        wanted = SQUAD_CUES.get(cue)
        return (
            self.fits(t, seconds, cue)
            and (wanted is None or _meets(wanted, people(self.match, t)))
            and all(
                t + seconds + GAP <= s.t or s.t + s.seconds + GAP <= t
                for s in self.slots
            )
        )

    def redundant(self, t: float, cue: str) -> bool:
        """近くの句と同じことを言うことになるか。"""

        def near(cues: frozenset[str] | set[str], seconds: float) -> bool:
            return any(
                s.cue in cues and abs(s.since - t) < seconds
                for s in self.slots
            )

        same = [s for s in self.slots if s.cue == cue]
        if cue in SPACED_CUES and any(
            abs(s.t - t) < RARE_CUES.get(cue, REST) for s in same
        ):
            return True
        if cue == "kill":
            return any(abs(s.t - t - CUES[cue].delay) < 5 for s in same)
        if cue in ("first_lead", "first_lost"):
            return near({cue + "20"}, 10)
        if cue == "lead20":
            return near({"first_lead20"}, 10)
        if cue == "sp_us":
            return near({"sp_me", "sp_go"}, 10)
        return cue in RETURN_CUES and near(RETURN_CUES, 4)

    def place_cues(self) -> None:
        for since, cue in self.cues:
            if self.redundant(since, cue):
                continue
            lines = self.pool(cue, since, since)
            if not lines:
                continue
            rule = CUES[cue]
            # 短い句ばかりにならないよう、まず3本が入る場所を探す
            found = next(
                (
                    (since + rule.delay + wait, seconds)
                    for seconds in _room_for(lines)
                    for wait in _steps(0, rule.slack + 0.01, 0.05)
                    if self.free(since + rule.delay + wait, seconds, cue)
                ),
                None,
            )
            if found is None:
                continue
            at, seconds = found
            allowed = {v.name for v in self.pool(cue, since, at)}
            self.slots.append(
                _Slot(
                    at,
                    cue,
                    seconds,
                    since,
                    [v for v in lines if v.name in allowed],
                )
            )

    def fill_quiet(self) -> None:
        """長い沈黙の中ほどに、状況に合うつなぎを置く。"""
        overtime = self.match.overtime
        end = min(self.finish, self.match.duration)
        stop = min(end, overtime[0] if overtime else end) - 4
        while self._fill_once(stop):
            pass

    def _fill_once(self, stop: float) -> bool:
        starts = [
            self.match.zero,
            *sorted(s.t + s.seconds for s in self.slots),
        ]
        ends = [*sorted(s.t for s in self.slots), stop]
        quiet = zip(starts, ends, strict=True)
        for a, b in sorted(quiet, key=lambda g: g[0] - g[1]):
            if b - a <= QUIET:
                return False
            middle = (a + b) / 2
            for t in sorted(
                _steps(a + 3, b - 5, 0.25), key=lambda v: abs(v - middle)
            ):
                slot = self._filler(t)
                if slot is not None:
                    self.slots.append(slot)
                    return True
        return False

    def _filler(self, t: float) -> _Slot | None:
        cue = _lull(self.match, t)
        if cue == "push_them" and any(
            s.cue == cue and abs(s.t - t) < QUIET for s in self.slots
        ):  # 押され続けると、ほかに言える句が無い
            return None
        lines = self.usable(cue, t)
        if not lines:
            return None
        seconds = _room_for(lines)[0]
        if not self.free(t, seconds, cue) or any(
            t - 0.6 < e.t < t + seconds + 0.4 for e in self.match.events
        ):
            return None
        return _Slot(t, cue, seconds, t, lines)

    def choose(self, key: str, past: Sequence[str]) -> list[SpokenLine]:
        said, rng = list(past), random.Random(zlib.crc32(key.encode()))
        used: set[str] = set()
        out: list[SpokenLine] = []
        self.slots.sort(key=lambda s: s.t)
        for i, slot in enumerate(self.slots):
            after = self.slots[i + 1].t if i + 1 < len(self.slots) else None
            # 次の句にかかる長い言い回しは外して選ぶ
            fits = [
                v
                for v in slot.candidates
                if self.fits(slot.t, v.seconds, slot.cue)
                and (after is None or slot.t + v.seconds + GAP <= after)
            ]
            # この試合でまだ言っていない句があれば、そちらから
            fits = [v for v in fits if v.name not in used] or fits
            line = _pick(
                fits or [min(slot.candidates, key=lambda v: v.seconds)],
                said,
                rng,
            )
            used.add(line.name)
            said.append(line.name)
            out.append(SpokenLine(slot.t, slot.cue, line))
        return out


def plan_commentary(
    match: MatchReading,
    bank: Sequence[VoiceLine],
    key: str,
    past: Sequence[str] = (),
) -> list[SpokenLine]:
    """1試合の実況。key が同じなら同じ句になる。past は使った句の古い順。"""
    planner = _Planner(match, bank)
    planner.place_cues()
    planner.fill_quiet()
    return _sound_lines(match, planner.choose(key, past))


def _sound_lines(
    match: MatchReading, lines: Sequence[SpokenLine]
) -> list[SpokenLine]:
    """置いた後の結果を見て、場面と食い違う句を外す。"""
    out: list[SpokenLine] = []
    for spoken in lines:
        line = spoken.line
        wanted = SQUAD_CUES.get(spoken.cue)
        rule = CUES.get(spoken.cue)
        hidden = (rule is None or rule.priority < 8) and any(
            spoken.t < b and a < spoken.t + line.seconds * 0.6
            for a, b in match.hide
        )
        if (
            not satisfies(line.conditions, facts_at(match, spoken.t))
            or (wanted and not _meets(wanted, people(match, spoken.t)))
            or hidden
            or (out and spoken.t - out[-1].end < 0.1)
        ):
            continue
        out.append(spoken)
    return out
