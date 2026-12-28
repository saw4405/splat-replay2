"""毎秒12コマの通し読み。カウント・形勢・撃破・画面の隠れ・勝敗を取る。"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import (
    CountStep,
    EventKind,
    MatchEvent,
    MatchRule,
    Span,
)

from ..errors import DecorationError
from ..gate import Gate
from ..media import SCAN_FPS, read_frames
from .count_badges import COUNT_BAND, read_counts, read_penalty
from .matching import (
    Array,
    Image,
    brightest,
    crop,
    darkest,
    falling_steps,
    similarity,
    spans,
)

RATE = SCAN_FPS["screen"]
TEMPLATES = ("templates_rules", "templates", "templates_map")
# ソマルが小さく喜ぶ通知（確保した・突破した/うばった・こわした）
_CHEER = {"area": ("area",), "hoko": ("gate", "steal"), "asari": ("goal",)}
_NOTICE = (560, 262, 1360, 358)
# ナワバリの「ピンチ！」札。左は対称の位置（実録画では未確認）
_PINCH = {"us": (330, 8, 600, 112), "them": (1300, 8, 1540, 112)}
_CLOCK = (905, 48, 1015, 104)

Marks = list[tuple[float, dict[str, float]]]


@dataclass(frozen=True)
class ScreenScan:
    count: Mapping[str, tuple[CountStep, ...]]
    penalty_us: tuple[CountStep, ...]
    sway: tuple[CountStep, ...]
    events: tuple[MatchEvent, ...]
    badge: tuple[CountStep, ...]
    hide: tuple[Span, ...]
    maps: tuple[Span, ...]
    overtime: tuple[Span, ...]
    dead: tuple[Span, ...]
    alive: tuple[Span, ...]
    clock: tuple[Span, ...]


def team_colors(path: Path, duration: float) -> Array:
    """上部の編成アイコンの地色から、両チームのインク色（BGR）を取る。"""
    acc: list[list[Array]] = [[], []]

    def shot(i: int) -> Image | None:
        frames = read_frames(
            path, fps=10, start=duration * (0.12 + 0.05 * i), seconds=0.1
        )
        f = next(frames, None)
        frames.close()
        return f

    with ThreadPoolExecutor(4) as threads:
        shots = list(threads.map(shot, range(14)))
    for f in shots:
        if f is None:
            continue
        for j, box in enumerate(((530, 30, 880, 110), (1045, 30, 1395, 110))):
            c = crop(f, box).reshape(-1, 3)
            vivid = c.max(1).astype(int) - c.min(1) > 70
            acc[j].append(c[vivid & (c.max(1) > 120)])
    out = []
    for found in acc:
        px = np.concatenate(found) if found else np.empty((0, 3), np.uint8)
        if not len(px):
            raise DecorationError("両チームのインクの色を読めません")
        q, n = np.unique(px // 20, axis=0, return_counts=True)
        out.append(np.median(px[(px // 20 == q[n.argmax()]).all(1)], 0))
    return np.array(out)


def _feed_rows(f: Image, tpl: Array) -> int:
    """「をたおした！」の段数。"""
    g = darkest(f[770:1070, 850:1240])
    r = cv2.matchTemplate(g, np.asarray(tpl), cv2.TM_CCOEFF_NORMED).max(1)
    n = 0
    while r.max() > 0.80:
        y = int(r.argmax())
        n += 1
        r[max(0, y - 25) : y + 25] = 0
    return n


def _scores(
    f: Image, rule: MatchRule, z: Mapping[str, Array]
) -> dict[str, float]:
    """画面の状態を示す表示が、どれだけはっきり出ているか。"""
    s: dict[str, float] = {}
    for k in ("dead", "map", "win", "lose", "tagL", "tagR"):
        s[k] = similarity(crop(f, z[f"{k}_r"]), z[k])
    # 白文字だけを比べる（背景の色に左右されない）
    for k in ("gate", "down"):
        s[k] = similarity(
            darkest(crop(f, z[f"{k}_r"])), np.asarray(z[k]).min(2)
        )
    # 左上の×は「保存しています」に隠れることがあるので、マップ下中央の
    # 「スタート地点」も見る。「カモン」は生きて画面に戻った印
    for k in ("start", "alive"):
        s[k] = similarity(darkest(crop(f, z[f"{k}_r"])), z[k])
    if rule in _CHEER:
        n = darkest(crop(f, _NOTICE))
        s["cheer"] = max(
            similarity(n, t if t.ndim == 2 else np.asarray(t).min(2))
            for t in (z[k] for k in _CHEER[rule])
        )
    if rule == "nawabari":
        for k, box in _PINCH.items():
            s[f"pinch_{k}"] = similarity(crop(f, box)[..., 1], z["pinch"])
    clock = crop(f, _CLOCK)
    b = brightest(clock)
    # 黒いだけの画面を時計と取り違えない
    s["clock"] = float((b < 60).mean()) if (b > 190).mean() > 0.04 else 0.0
    k = clock.astype(int)
    orange = (
        (k[..., 2] > 190)
        & (k[..., 1] > 60)
        & (k[..., 1] < 150)
        & (k[..., 0] < 70)
    )
    s["ot"] = float(orange.mean())  # 橙の「延長中！」札
    return s


def _badge_left(
    seq: list[tuple[float, int, int]],
) -> tuple[CountStep, ...]:
    """相手のカウント札の左端。相手が進むほど左へ動く。"""
    out: list[CountStep] = []
    for i in range(2, len(seq)):
        x = sorted(q[2] for q in seq[i - 2 : i + 1])[1] + COUNT_BAND[0] - 24
        if not out or x < out[-1].value - 3:
            out.append(CountStep(seq[max(0, i - 2)][0], int(x)))
    return tuple(out)


def _penalties(
    seq: list[tuple[float, int | None, int]],
) -> tuple[CountStep, ...]:
    """ペナルティの変わり目。消えたと言える根拠があるときだけ 0 にする。"""
    out = [CountStep(0.0, 0)]
    base = 100  # 最後にペナルティを読めたときの、のこりカウント
    for i, (t, p, c) in enumerate(seq):
        near = [w for a, w, _ in seq[max(0, i - 2) : i + 3] if abs(a - t) < 1]
        v, n = Counter(near).most_common(1)[0]
        last = out[-1].value
        if p is not None:
            if v == p and n >= 3:
                base = c
                if p != last:
                    out.append(CountStep(t, p))
        elif (
            last
            and all(w is None for _, w, _ in seq[i : i + 5])
            and (last <= 2 or c < base)  # 使い切ってからカウントが進む
        ):
            out.append(CountStep(t, 0))
    return tuple(out)


def _sway(marks: Marks) -> tuple[CountStep, ...]:
    """ナワバリの優劣。相手に「ピンチ！」なら +1、自チームなら -1。"""
    out = [CountStep(0.0, 0)]
    seq = [
        (t, 1 if s["pinch_them"] > 0.7 else -1 if s["pinch_us"] > 0.7 else 0)
        for t, s in marks
        if s["clock"] > 0.35 and s["map"] < 0.6
    ]
    for i, (t, v) in enumerate(seq):
        steady = sum(w == v for _, w in seq[i : i + 12])
        if v != out[-1].value and steady >= (5 if v else 11):
            out.append(CountStep(round(t, 3), v))
    return tuple(out)


def _new_notices(rows: list[tuple[float, int]]) -> list[tuple[float, int]]:
    """撃破の通知が増えた (およその時刻, 増える前の段数)。"""
    out: list[tuple[float, int]] = []
    for i in range(1, len(rows)):
        t, n = rows[i]
        base = rows[i - 1][1]
        if n <= base or max(r for _, r in rows[max(0, i - 4) : i]) >= n:
            continue
        out.append((t, base))
    return out


def kill_time(
    path: Path, t: float, base: int, tpl: Array, gate: Gate
) -> float | None:
    """撃破の時刻。前後を60fpsで見直し、通知が出たコマに合わせる。"""
    start = t - 0.25
    frames = read_frames(path, fps=60, start=start, seconds=0.35, gate=gate)
    try:
        for j, f in enumerate(frames):
            if _feed_rows(f, tpl) > base:
                return round(start + j / 60, 3)
    finally:
        frames.close()
    return None


def _lead_tags(marks: Marks) -> list[MatchEvent]:
    """どちらがリードか。画面の「リード！」札の側で決める。"""
    tags: list[MatchEvent] = []
    for t, s in marks:
        if s["tagL"] > 0.7:
            tags.append(MatchEvent(t, "lead"))
        if s["tagR"] > 0.7:
            tags.append(MatchEvent(t, "lost"))
    out: list[MatchEvent] = []
    for i, tag in enumerate(tags):
        now = out[-1].kind if out else None
        same = sum(w.kind == tag.kind for w in tags[i : i + 5])
        if tag.kind != now and same >= 4:
            out.append(MatchEvent(round(tag.t, 3), tag.kind))
    return out


class ScreenMarks:
    """毎コマの読み。まとめる前なので、区切って読んでもつなげられる。"""

    def __init__(self) -> None:
        self.raw: dict[str, list[tuple[float, int, int]]] = {
            "us": [],
            "them": [],
        }
        self.penalty: list[tuple[float, int | None, int]] = []
        self.rows: list[tuple[float, int]] = []
        self.marks: Marks = []

    def add(
        self,
        i: int,
        f: Image,
        rule: MatchRule,
        ink: Array,
        z: Mapping[str, Array],
    ) -> None:
        """録画の先頭から i コマ目を読む。"""
        t = i / RATE
        for side, value, x in read_counts(f, rule, z, ink):
            self.raw[side].append((round(t, 3), value, x))
            if side == "us" and rule in ("area", "asari"):
                penalty = read_penalty(f, side, z)
                self.penalty.append((round(t, 3), penalty, value))
        self.rows.append((t, _feed_rows(f, z["feed"])))
        self.marks.append((t, _scores(f, rule, z)))


def summarize(
    scans: Sequence[ScreenMarks],
    rule: MatchRule,
    find_kills: Callable[[list[tuple[float, int]]], list[float | None]],
) -> ScreenScan:
    """区切って読んだものをつなぎ、出来事と区間にまとめる。

    find_kills は、通知が増えた所ごとに kill_time を求める。
    """
    raw = {k: [q for s in scans for q in s.raw[k]] for k in ("us", "them")}
    penalty = [q for s in scans for q in s.penalty]
    rows = [q for s in scans for q in s.rows]
    marks = [q for s in scans for q in s.marks]

    def on(key: str, th: float) -> list[float]:
        return [t for t, s in marks if s[key] > th]

    maps = spans(sorted({*on("map", 0.8), *on("start", 0.8)}), 0.4, 0.15)
    dead = spans(sorted({*on("dead", 0.8), *on("down", 0.75)}), 0.7, 0.4)
    # 復活直後は「カモン」が半透明なので、「やられた」との差でも区別する
    alive = spans(
        [
            t
            for t, s in marks
            if s["alive"] > 0.5 and s["alive"] > s["down"] + 0.2
        ],
        0.15,
        0.2,
    )
    # マップを閉じて残っていた通知が見えても、新しい撃破とは数えない
    events = [
        MatchEvent(t, "kill")
        for t in find_kills(_new_notices(rows))
        if t is not None and not any(-0.1 < t - b < 0.7 for _, b in maps)
    ]
    if rule != "nawabari":
        cheer = on("cheer" if rule in _CHEER else "gate", 0.7)
        events += [MatchEvent(a, "gate") for a, _ in spans(cheer, 1.0, 0.3)]
        events += _lead_tags(marks)
    ends: tuple[EventKind, EventKind] = ("win", "lose")
    for kind in ends:
        seen = on(kind, 0.8)
        if len(seen) >= 4:
            events.append(MatchEvent(round(seen[0], 2), kind))
    ticks = {
        v / 20
        for a, b in dead + maps
        for v in range(int(a * 20), int(b * 20) + 1)
    }
    steps = {
        side: tuple(
            CountStep(t, v)
            for t, v in falling_steps(
                [q[:2] for q in seen], fast=rule != "yagura"
            )
        )
        for side, seen in raw.items()
    }
    return ScreenScan(
        count=steps,
        penalty_us=_penalties(penalty),
        sway=_sway(marks) if rule == "nawabari" else (),
        events=tuple(sorted(events, key=lambda e: e.t)),
        badge=(_badge_left(raw["them"]) if rule in ("yagura", "hoko") else ()),
        hide=tuple(spans(sorted(ticks), 0.6, 0.1)),
        maps=tuple(maps),
        overtime=tuple(spans(on("ot", 0.22), 1.0, 0.4)),
        dead=tuple(dead),
        alive=tuple(alive),
        clock=tuple(spans(on("clock", 0.35), 1.0, 1.0)),
    )
