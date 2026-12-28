"""個人リザルトの型を、試合の事実から選ぶ。"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, replace
from typing import Literal, get_args

from ..models.match_reading import MatchReading
from ..models.match_story import MatchRecord, MatchStory, Tally

Pattern = Literal[
    "news",
    "hi",
    "extra",
    "revenge",
    "regular",
    "cover",
    "jaws",
    "alive",
    "gold",
    "duel",
    "receipt",
    "huge",
    "all",
    "card",
    "want",
]
# 同じくらい使っていなければ、めずらしい条件ほど上に置いたこの順で選ぶ
ORDER: tuple[Pattern, ...] = get_args(Pattern)
# 自分や相手の姿を切り抜けないと作れない型
NEEDS_HERO: tuple[Pattern, ...] = (
    "news",
    "cover",
    "alive",
    "gold",
    "duel",
    "huge",
    "card",
    "want",
)
NEEDS_FOE: tuple[Pattern, ...] = ("duel", "revenge")
BOARD_SECONDS = 2.4  # 板がこれより短い試合では作り直さない
_RECORD_LEAST = 8  # 最多・最少を言うのに要る試合数
_HIGH_LEAST = 5
_SHORT = 240  # これより早く終わった試合の「最少」は言わない


@dataclass(frozen=True)
class Rival:
    """自分といちばん倒し合った相手。"""

    slot: int
    weapon: str
    won: int
    lost: int

    @property
    def total(self) -> int:
        return self.won + self.lost


@dataclass(frozen=True)
class Panel:
    """見せ場のコマ。"""

    t: float
    text: str
    times: tuple[float, ...] = ()  # 山の候補
    count: int = 1  # そこまでに続けて倒した人数
    wipe: bool = False
    sub: str | None = None
    main: bool = False


@dataclass(frozen=True)
class Best:
    """最近の試合でいちばんの数。"""

    kind: Literal["kill", "special", "death"]
    value: int
    matches: int


@dataclass(frozen=True)
class _Scene:
    t: float
    times: tuple[float, ...]
    count: int
    first: float
    last: float
    text: str
    weight: float
    big: bool
    wipe: bool = False
    sub: str | None = None


def find_rival(story: MatchStory) -> Rival | None:
    """撃破は枠、やられた相手は死因のブキ（相手に1人だけのとき）で数える。

    ブキの分からない相手がいると、同じブキの別人にやられた可能性が残るので
    決めない。
    """
    if None in story.them:
        return None
    best: Rival | None = None
    for slot, weapon in enumerate(story.them):
        if weapon is None or story.them.count(weapon) != 1:
            continue
        won = sum(k.slot == slot for k in story.kills)
        lost = sum(f.by_weapon and f.cause == weapon for f in story.falls)
        if won and lost and (best is None or won + lost > best.total):
            best = Rival(slot, weapon, won, lost)
    return best


def longest_life(
    match: MatchReading, story: MatchStory
) -> tuple[float, float]:
    """いちばん長く、たおされなかった区間。"""
    start, best = match.zero, (0.0, 0.0)
    falls = [(f.t, f.until) for f in story.falls]
    for t, until in [*falls, (match.play[1], 0.0)]:
        if t - start > best[1] - best[0]:
            best = (start, t)
        start = until
    return best


def _scenes(match: MatchReading) -> list[_Scene]:
    """自分の見せ場。続けて起きたことは1場面にまとめ、強い3つを時刻順に。"""
    out: list[_Scene] = []
    for g in match.multi_kills:
        # 同時に倒した瞬間があれば、そこを山にする
        tie = max(g, key=lambda t: sum(abs(t - q) < 0.3 for q in g))
        same = sum(abs(tie - q) < 0.3 for q in g)
        n = len(g)
        text = f"{n}人まとめて！" if same == n else f"{n}人連続！"
        out.append(
            _Scene(
                t=tie if same > 1 else g[-1],
                times=(tie,) if same > 1 else g,
                count=n,
                first=g[0],
                last=g[-1],
                text=text,
                weight=n + same * 0.5,
                big=n >= 3 or same >= 2,
            )
        )
    for w in match.wipeouts:
        at = next(
            (i for i, s in enumerate(out) if s.first - 1 <= w.t <= s.last + 6),
            None,
        )
        if at is None:
            text = "相手が全滅！"
            out.append(
                _Scene(w.t, (w.t,), 1, w.t, w.t, text, 2.6, False, wipe=True)
            )
        else:
            out[at] = replace(
                out[at],
                sub="そのまま相手が全滅",
                weight=out[at].weight + 2,
            )
    strong = sorted(out, key=lambda s: -s.weight)[:3]
    return sorted(strong, key=lambda s: s.t)


def highlight_panels(match: MatchReading) -> tuple[Panel, ...]:
    """見せ場のコマ。1つだけなら、その場面を瞬間ごとに割る。"""
    scenes = _scenes(match)
    if len(scenes) != 1:
        top = max(scenes, key=lambda s: s.weight, default=None)
        return tuple(
            Panel(s.t, s.text, s.times, s.count, s.wipe, s.sub, s is top)
            for s in scenes
        )
    scene = scenes[0]
    group: tuple[float, ...] = next(
        (g for g in match.multi_kills if g[0] == scene.first), ()
    )
    out: list[Panel] = []
    n, rest = 0, list(group)
    while rest:
        k = sum(abs(t - rest[0]) < 0.3 for t in rest)
        n += k
        t, rest = rest[k - 1], rest[k:]
        text = f"{k}人まとめて！" if k > 1 else f"{n}人目！"
        out.append(Panel(t, text, (t,), n))
    if scene.sub:
        w = min(q.t for q in match.wipeouts if q.t >= scene.first - 1)
        if w - out[-1].t < 0.4:
            out[-1] = replace(out[-1], sub="相手が全滅！")
        else:
            out.append(Panel(w, "相手が全滅！", (w,), n, wipe=True))
    out = out[-3:]
    return tuple(replace(p, main=p is out[-1]) for p in out)


def overtime_kills(
    match: MatchReading, story: MatchStory
) -> tuple[tuple[float, ...], float] | None:
    """延長に入ってから自分がたおした時刻と、延長の終わり。"""
    if not match.overtime:
        return None
    a, b = match.overtime
    times = tuple(k.t for k in story.kills if a <= k.t <= b)
    return (times, b) if times else None


def regular_customer(story: MatchStory) -> tuple[int, int] | None:
    """自分が4回以上たおした同じ相手（枠, 回数）。アシストは数えない。"""
    slots = [k.slot for k in story.kills if k.slot is not None]
    if not slots:
        return None
    slot = max(slots, key=slots.count)
    return (slot, slots.count(slot)) if slots.count(slot) >= 4 else None


def best_of(
    story: MatchStory, seconds: float, past: Sequence[Tally]
) -> Best | None:
    """最近の試合でいちばんの数。試合数が足りないうちは言わない。"""
    if len(past) < _RECORD_LEAST:
        return None
    now, n = story.tally, len(past) + 1
    if now.kill > max(p.kill for p in past):
        return Best("kill", now.kill, n)
    if now.special > max(p.special for p in past):
        return Best("special", now.special, n)
    if seconds >= _SHORT and now.death < min(p.death for p in past):
        return Best("death", now.death, n)
    return None


def is_high(value: float | None, past: Sequence[float]) -> bool:
    """これまでの上位4分の1に入る値か。"""
    if value is None or len(past) < _HIGH_LEAST:
        return False
    ranked = sorted(past)
    at = 0.75 * (len(ranked) - 1)
    low = int(at)
    high = min(low + 1, len(ranked) - 1)
    return value >= ranked[low] + (ranked[high] - ranked[low]) * (at - low)


def fitting_patterns(
    match: MatchReading,
    story: MatchStory,
    recent: Sequence[Tally],
    records: Sequence[MatchRecord],
) -> list[Pattern]:
    """当てはまる型を、めずらしい順に。トレカと手配書はいつでも残る。"""
    rival = find_rival(story)
    won = match.finish is not None and match.finish.kind == "win"
    a, b = longest_life(match, story)
    points = [r.points for r in records if r.points is not None]
    fits: dict[Pattern, Callable[[], bool]] = {
        "news": lambda: best_of(story, match.duration, recent) is not None,
        "hi": lambda: (
            any(s.big for s in _scenes(match))
            and len(highlight_panels(match)) >= 2
        ),
        "extra": lambda: overtime_kills(match, story) is not None,
        "revenge": lambda: rival is not None and rival.lost > rival.won,
        "regular": lambda: regular_customer(story) is not None,
        "cover": lambda: story.has_medal("注目された時間 No.1"),
        # 絵のソマルが大喜びなので、負けた試合では使わない
        "jaws": lambda: won and story.has_medal("サメライド No.1"),
        "alive": lambda: is_high(b - a, [r.life for r in records]),
        "gold": lambda: (
            len(story.medals) == 3 and all(m.gold for m in story.medals)
        ),
        "duel": lambda: rival is not None and rival.won >= rival.lost,
        "receipt": lambda: story.has_medal("インク消費量 No.1"),
        "huge": lambda: is_high(story.points, points),
        "all": lambda: {0, 1, 2, 3} <= {k.slot for k in story.kills},
        "card": lambda: True,
        # 塗りポイントが懸賞金になるので、読めなければ出せない
        "want": lambda: story.points is not None,
    }
    return [p for p in ORDER if fits[p]()]


def choose_pattern(
    fits: Collection[Pattern], used: Sequence[str | None]
) -> Pattern | None:
    """号外、ハイライト、残りはいちばん長く使っていないもの、の順に選ぶ。"""
    if not fits:
        return None
    recent = [u for u in reversed(used) if u is not None]

    def age(pattern: Pattern) -> int:
        return recent.index(pattern) if pattern in recent else 999

    if "news" in fits and age("news") >= 1:
        return "news"
    if "hi" in fits and age("hi") >= 2:
        return "hi"
    return max(fits, key=lambda p: (age(p), -ORDER.index(p)))
