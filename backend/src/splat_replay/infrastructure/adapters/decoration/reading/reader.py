"""録画1本の読み取りをまとめ、確かに読めたことだけを MatchReading にする。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Executor, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from splat_replay.domain.models.match_reading import (
    CountWhileDead,
    MatchReading,
    MatchRule,
    OwnDeath,
    Side,
    Span,
    SquadState,
)

from splat_replay.domain.models.match_story import (
    MatchStory,
    OwnFall,
    OwnKill,
    Tally,
)

from ..assets import DecorationAssets
from ..errors import DecorationError
from ..gate import Gate
from ..media import HEIGHT, WIDTH, parts, probe, read_frames, read_scan
from splat_replay.domain.services.match_climax import wipeouts

from . import timeline
from .count_badges import read_counts
from .death_cause import (
    SPECIALS,
    TEXT_BOX,
    WHITE,
    DeathCauseReader,
    weapon_names,
)
from .duels import own_slot, victims
from .hud import (
    COUNT_TEMPLATES,
    RATE,
    HudReader,
    HudScan,
    join_hud,
    shows_game,
    victim_name,
)
from .drinks import CanHit, can_mark, find_cans
from .matching import Array, Image, falling_steps
from .result_board import (
    board_time,
    read_board,
    read_medals,
    read_points,
    spawn_time,
)
from .screen_scan import (
    TEMPLATES,
    ScreenMarks,
    ScreenScan,
    kill_time,
    summarize,
    team_colors,
)
from .squad import Lamps, read_lamps, squad_changes
from .weapons import read_weapons

# 時計から求めた開始は「最初に 4:59 と読めた時刻」寄りで、時計が動き出す
# 時刻より遅い（14試合で 0.85〜1.05 秒）
_CLOCK_LAG = 0.95
_READERS = 4  # 短い区間を、同時に読む数


@dataclass(frozen=True)
class MatchProfile:
    """アプリが録画のときに記録した、この試合の情報。"""

    weapons_dir: Path  # ブキの見本
    allies: tuple[str, ...]
    enemies: tuple[str, ...]
    tally: Tally
    day: tuple[int, int]


@dataclass(frozen=True)
class SideScan:
    """通し読みのついでに集めた、ランプとドリンクの演出の材料。"""

    lamps: list[Lamps | None]
    bands: dict[int, Image]  # 3コマに1つ、編成アイコンの帯の画像
    cans: list[CanHit]


@dataclass(frozen=True)
class _Part:
    screen: ScreenMarks
    hud: HudScan
    side: SideScan


def scan_part(
    root: Path,
    path: Path,
    rule: MatchRule,
    ink: Array,
    start: float,
    seconds: float | None,
    gate: Gate,
) -> _Part:
    """録画の1区間を、1回のデコードですべて読む。"""
    assets = DecorationAssets(root)
    z, base = assets.templates(*TEMPLATES), assets.templates(*COUNT_TEMPLATES)
    reader = HudReader(assets.templates("templates_hud"), base)
    can = can_mark(root)
    screen, hud = ScreenMarks(), HudScan([], {"us": [], "them": []}, {})
    side = SideScan([], {}, [])
    for q in read_scan(path, start, seconds, gate):
        if q.kind == "screen":
            screen.add(q.index, q.image, rule, ink, z)
        elif q.kind == "hud":
            hud.add(q.index, q.image, rule, ink, reader, base)
        else:
            lamps = read_lamps(q.image, ink)
            side.lamps.append(lamps)
            if lamps is not None and q.index % 3 == 0:
                side.bands[q.index] = q.image
            assert q.small is not None
            side.cans.extend(find_cans(q.small, q.index, can))
    return _Part(screen, hud, side)


def _scan(
    root: Path,
    path: Path,
    rule: MatchRule,
    ink: Array,
    duration: float,
    pool: Executor,
    gate: Gate,
    on_part: Callable[[int, int], None] | None = None,
) -> tuple[ScreenScan, HudScan, SideScan]:
    """録画の全体を、区切って並列に読む。"""
    jobs = [
        pool.submit(scan_part, root, path, rule, ink, start, seconds, gate)
        for start, seconds in parts(duration)
    ]
    if on_part:
        for done, _ in enumerate(as_completed(jobs), 1):
            on_part(done, len(jobs))
    got = [job.result() for job in jobs]
    feed = DecorationAssets(root).templates(*TEMPLATES)["feed"]

    def kills(found: list[tuple[float, int]]) -> list[float | None]:
        times = [
            pool.submit(kill_time, path, t, base, feed, gate)
            for t, base in found
        ]
        return [job.result() for job in times]

    return (
        summarize([p.screen for p in got], rule, kills),
        join_hud([p.hud for p in got]),
        SideScan(
            [q for p in got for q in p.side.lamps],
            {i: band for p in got for i, band in p.side.bands.items()},
            [q for p in got for q in p.side.cans],
        ),
    )


def _closing(
    steps: list[tuple[float, int]], raw: Sequence[tuple[float, int]]
) -> list[tuple[float, int]]:
    """終了間際に一気に進んだカウント。下がり続けて終わる読みはそのまま採る。"""
    tail: list[tuple[float, int]] = []
    for t, v in reversed(raw):
        if (
            t < raw[-1][0] - 5
            or t <= steps[-1][0]
            or v > steps[-1][1]
            or (tail and v < tail[-1][1])
        ):
            break
        tail.append((t, v))
    if len(tail) >= 3:
        for t, v in reversed(tail):
            if v < steps[-1][1]:
                steps.append((t, v))
    return steps


def _covers(hide: Sequence[Span], squad: Sequence[SquadState]) -> list[Span]:
    """隠れの前後で、編成アイコンも見えない短い間を足す。"""
    out = [list(h) for h in hide]
    for now, after in zip(squad, squad[1:]):
        a, b = now.t, after.t
        if now.us is not None or not 0.5 <= b - a <= 4:
            continue
        near = next(
            (h for h in out if a <= h[1] + 0.4 and b >= h[0] - 0.4), None
        )
        if near and (a < near[0] - 0.25 or b > near[1] + 0.25):
            near[0], near[1] = min(near[0], a), max(near[1], b)
    out.sort()
    joined: list[list[float]] = []
    for h in out:
        if joined and h[0] <= joined[-1][1] + 0.1:
            joined[-1][1] = max(joined[-1][1], h[1])
        else:
            joined.append(h)
    return [(a, b) for a, b in joined]


class _WhileDeadReader:
    """倒れている間に進んだカウントを、前後の画面を直接読んで求める。"""

    def __init__(
        self,
        path: Path,
        rule: MatchRule,
        ink: Array,
        z: Mapping[str, Array],
        counts: Mapping[str, list[tuple[float, int]]],
        gate: Gate,
    ) -> None:
        self._path = path
        self._rule = rule
        self._ink = ink
        self._z = z
        self._counts = counts
        self._gate = gate

    def read(self, death: Span, seen: float | None) -> CountWhileDead:
        start, until = death
        if seen is None or seen - until >= 4:
            return CountWhileDead(start, None, None, None)
        before = self._shown(start - 0.8, last=True)
        after = self._shown(seen, last=False)
        moved: dict[str, int | None] = {}
        for side in ("us", "them"):
            x, y = before[side], after[side]
            moved[side] = (
                x - y if x is not None and y is not None and x >= y else None
            )
        known = any(v is not None for v in moved.values())
        return CountWhileDead(
            start, seen if known else None, moved["us"], moved["them"]
        )

    def _shown(self, t: float, *, last: bool) -> dict[str, int | None]:
        """t から0.8秒の間のカウント。読みが食い違うときは None。"""
        got: dict[str, list[int]] = {"us": [], "them": []}
        for f in read_frames(
            self._path,
            fps=10,
            start=round(t, 2),
            seconds=0.8,
            hwaccel=True,
            gate=self._gate,
        ):
            if not shows_game(f):
                continue
            seen = {
                side: v
                for side, v, _ in read_counts(
                    f, self._rule, self._z, self._ink
                )
            }
            for side, v in seen.items():
                got[side].append(v)
        out: dict[str, int | None] = {}
        for side, v in got.items():
            if (
                len(v) >= 2
                and max(v) - min(v) <= 3
                and all(a >= b for a, b in zip(v, v[1:]))
            ):
                out[side] = v[-1] if last else v[0]
                continue
            # ヤグラとホコは、まだ進めていない側の札が出ない
            reached = next(
                (n for x, n in reversed(self._counts[side]) if x <= t + 0.8),
                100,
            )
            unseen = (
                not v and reached >= 100 and self._rule in ("yagura", "hoko")
            )
            out[side] = 100 if unseen else None
        return out


def _knockout(
    counts: Mapping[str, list[tuple[float, int]]] | None,
    in_overtime: bool,
    end: float,
    zero: float,
) -> bool | None:
    """時計を残して終われば確実。延長で 0 が読めなければ決めない。"""
    if counts is None:
        return None
    if any(steps[-1][1] == 0 for steps in counts.values()):
        return True
    return None if in_overtime else end < zero - 3


def _wiped(
    squad: Sequence[SquadState],
    side: Side,
    gauge: Sequence[tuple[float, float]],
    maps: Sequence[Span],
    start: float,
    end: float,
) -> tuple[float, ...]:
    """side の4人が全員倒れた時刻。HUDが見えていない間の読みは使わない。"""
    out: list[float] = []
    last = -9.0
    for s in squad:
        if (
            (s.us if side == "us" else s.them) == "xxxx"
            and start < s.t < end
            and any(abs(s.t - g) < 0.7 for g, _ in gauge)
            and not any(a - 0.4 <= s.t <= b + 0.4 for a, b in maps)
        ):
            if s.t - last > 5:
                out.append(s.t)
            last = s.t
    return tuple(out)


def _multi_kills(kills: Sequence[float]) -> tuple[tuple[float, ...], ...]:
    streaks: list[list[float]] = []
    for t in kills:
        if streaks and t - streaks[-1][-1] <= 5:
            streaks[-1].append(t)
        else:
            streaks.append([t])
    return tuple(tuple(s) for s in streaks if len(s) > 1)


def read_match(
    path: Path,
    rule: MatchRule,
    assets: DecorationAssets,
    profile: MatchProfile,
    pool: Executor,
    pool_gate: Gate,
    gate: Gate,
    on_part: Callable[[int, int], None] | None = None,
) -> tuple[MatchReading, Callable[[], MatchStory], SideScan]:
    """録画1本を読む。1試合として読めない録画は DecorationError にする。

    2つ目は、顔ぶれと成績を読む関数。時間が掛かるので、後でほかの読みと並べて
    呼ぶ。読めなければ例外になる。
    """
    duration, width, height = probe(path)
    if (width, height) != (WIDTH, HEIGHT):
        raise DecorationError(f"録画が {WIDTH}×{HEIGHT} ではありません")
    ink = np.asarray(team_colors(path, duration), np.float32)
    root = assets.root
    screen, hud, side = _scan(
        root, path, rule, ink, duration, pool, pool_gate, on_part
    )
    squad = squad_changes(side.lamps)

    frames = hud.frames
    clock = timeline.fit_clock(frames)
    if clock.agree <= 0.98:
        raise DecorationError("1試合分の録画として読めません")
    maps = timeline.map_spans(frames)
    overtime = timeline.overtime_spans(frames, clock)
    last = max(
        i / RATE
        for i, f in enumerate(frames)
        if f.clock is not None or f.overtime
    )
    end = min(last, overtime[0][1] if overtime else clock.zero)
    deaths = timeline.own_deaths(frames, maps, clock.start)
    gauge = timeline.gauge_readings(frames)
    # 1秒に1回だけ見る
    sampled = [
        (round(t, 1), round(v, 2))
        for t, v in [
            (t, v) for t, v in gauge if clock.start <= t < last + 0.1
        ][::5]
    ]
    counts = None
    while_dead: tuple[CountWhileDead, ...] = ()
    z = assets.templates(*COUNT_TEMPLATES)
    if rule != "nawabari":
        counts = {
            side: _closing(falling_steps(raw, fast=rule != "yagura"), raw)
            for side, raw in hud.counts.items()
        }
        reader = _WhileDeadReader(path, rule, ink, z, counts, gate)

        def moved(d: Span) -> CountWhileDead:
            shown = (t for t, _ in sampled if t >= d[1] + 0.6 and t < end - 1)
            return reader.read(d, next(shown, None))

        with ThreadPoolExecutor(_READERS) as threads:
            while_dead = tuple(threads.map(moved, deaths))
    causes = DeathCauseReader(
        assets.templates("death_causes"),
        weapon_names(profile.weapons_dir),
        profile.enemies,
    )
    finish = next(
        (e.t for e in screen.events if e.kind in ("win", "lose")), duration
    )
    # 勝敗画面を編成と読み違えたものを落とす
    playing = [s for s in squad if s.t < finish - 0.5]
    reliable = timeline.squad_is_reliable(squad, sampled, deaths, clock.start)
    trusted = playing if reliable else []
    us, them = (tuple(int(v) for v in color) for color in ink)
    with ThreadPoolExecutor(_READERS) as threads:
        causes_of = threads.map(
            lambda d: _cause(path, d, causes, gate) or (None, False), deaths
        )
        fallen = [
            OwnFall(a, b, *cause)
            for (a, b), cause in zip(deaths, causes_of, strict=True)
        ]
    kills = timeline.own_kills(frames)
    reading = MatchReading(
        rule=rule,
        duration=round(duration, 3),
        zero=round(clock.start - _CLOCK_LAG, 2),
        total=clock.total,
        us=(us[0], us[1], us[2]),
        them=(them[0], them[1], them[2]),
        count_us=screen.count["us"],
        count_them=screen.count["them"],
        penalty_us=screen.penalty_us,
        sway=screen.sway,
        raw_events=screen.events,
        badge=screen.badge,
        hide=tuple(
            _covers(screen.hide, [s for s in playing if s.t < finish - 3])
        ),
        clock_spans=screen.clock,
        overtime_spans=screen.overtime,
        dead_labels=screen.dead,
        alive_labels=screen.alive,
        squad=(
            (*playing, SquadState(round(finish - 0.5, 2), None, None))
            if reliable
            else ()
        ),
        notices=tuple(timeline.notices(frames)),
        specials=tuple(
            timeline.own_specials(gauge, deaths, clock.start, last + 0.1)
        ),
        deaths=tuple(
            OwnDeath(f.t, f.until, f.cause in SPECIALS) for f in fallen
        ),
        knockout=_knockout(counts, bool(overtime), end, clock.zero),
        multi_kills=_multi_kills([t for t, _ in kills]),
        wiped=_wiped(squad, "us", sampled, maps, clock.start, end),
        while_dead=while_dead,
        wipeouts=wipeouts(
            _wiped(squad, "them", sampled, maps, clock.start, end), trusted
        ),
        maps=screen.maps,
        raw_squad=tuple(playing),
    )
    if not reading.is_playable:
        raise DecorationError("試合中の区間を読めません")
    if reading.finish is None:
        raise DecorationError("勝敗の画面が映っていません")

    def story() -> MatchStory:
        names = [
            victim_name(hud.feeds[at[0]], at[1])
            if at and at[0] in hud.feeds
            else None
            for _, at in kills
        ]
        slots = victims([t for t, _ in kills], names, squad)
        return _read_story(
            path,
            reading,
            profile,
            assets,
            ink,
            clock.start,
            own_slot(squad, sampled, deaths, clock.start),
            tuple(
                OwnKill(t, slot)
                for (t, _), slot in zip(kills, slots, strict=True)
            ),
            tuple(fallen),
            gate,
        )

    return reading, story, side


def _read_story(
    path: Path,
    match: MatchReading,
    profile: MatchProfile,
    assets: DecorationAssets,
    ink: Array,
    start: float,
    slot: int | None,
    kills: tuple[OwnKill, ...],
    falls: tuple[OwnFall, ...],
    gate: Gate,
) -> MatchStory:
    seen = {f.cause for f in falls if f.cause and f.by_weapon}
    first = next((a for a, b in match.clock_spans if b - a > 20), None)
    with ThreadPoolExecutor(_READERS) as threads:
        weapons_job = threads.submit(
            read_weapons,
            path,
            start,
            ink,
            profile.weapons_dir,
            (*profile.allies, *profile.enemies),
            seen,
            gate,
        )
        board_job = threads.submit(read_board, path, match.duration, gate)
        shown_job = threads.submit(board_time, path, match.duration, gate)
        spawn_at = None if first is None else spawn_time(path, first, gate)
        who, board = weapons_job.result(), board_job.result()
        shown_at = None if board is None else shown_job.result()
    digits = [
        np.asarray(d)
        for d in np.asarray(assets.templates("templates_hud")["clock"])
    ]
    return MatchStory(
        own_slot=slot,
        us=(who[0], who[1], who[2], who[3]),
        them=(who[4], who[5], who[6], who[7]),
        kills=kills,
        falls=falls,
        tally=profile.tally,
        day=profile.day,
        points=None if board is None else read_points(board, digits),
        medals=() if board is None else read_medals(board),
        spawn_at=spawn_at,
        board_at=shown_at,
    )


def _cause(
    path: Path, death: Span, causes: DeathCauseReader, gate: Gate
) -> tuple[str, bool] | None:
    start, until = death
    if until - start <= 0.8:
        return None
    masks = [
        f.min(2) > WHITE
        for f in read_frames(
            path,
            fps=RATE,
            start=round(start + 0.4, 2),
            seconds=round(until - start - 0.2, 2),
            box=TEXT_BOX,
            hwaccel=True,
            gate=gate,
        )
    ]
    return causes.read(np.array(masks)) if len(masks) >= 3 else None
