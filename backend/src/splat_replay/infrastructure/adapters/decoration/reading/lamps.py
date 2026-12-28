"""倒れたイカランプで、いつ・どこにインクを弾けさせるかを読む。

ランプの輪郭は録画から作る。同じ状態のコマを重ねると、時間で動かない画素が
ゲームの表示、動く画素が背景になる。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from concurrent.futures import Executor, ThreadPoolExecutor
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
from numpy.typing import NDArray

from splat_replay.domain.models.match_reading import Span, SquadState

from ..assets import DecorationAssets
from ..errors import DecorationError
from ..gate import Gate
from ..media import HARDWARE, WIDTH, read_frames
from ..painting.compositing import blur, ellipse
from .matching import Array, Image
from .squad import (
    BAND,
    RATE,
    Lamps,
    lamp_center,
    read_lamps,
)

FPS = 60
CROP = 120  # 1ランプぶんの正規化サイズ（間隔の1.25倍の範囲）
CENTER_Y = 69
_HIT = 0.12  # 黒くなってから×が当たるまで
_CHUNK = 900
_THREADS = 4  # 見本に合わせ直すときの並列数
_FAR = 99.0
# この人数以上のランプが読めれば、画面に出ているとみなす。アサリの所持数や
# ブキの絵で、1人だけ読めないことが多い
_SEEN = 4
_MAP_PAD = 0.15

Key = tuple[int, int]  # 側（0 自チーム・1 相手）, 時計に近い順の番号
BurstKind = Literal["hit", "still", "soft"]
Floats = NDArray[np.floating]
Outline = Mapping[tuple[int, int, str], Floats]


@dataclass(frozen=True)
class LampBurst:
    start: float
    kind: BurstKind
    end: float


@dataclass(frozen=True)
class LampTrack:
    """毎コマのランプの位置と、弾ける区間。0コマ目が録画の先頭。"""

    visible: NDArray[np.bool_]
    spacing: Floats  # コマ × 側
    tag: Floats  # いちばん外の隣に「リード！」札が出ている度合い
    dead: NDArray[np.bool_]  # コマ × 側 × 番号
    bursts: Mapping[Key, tuple[LampBurst, ...]]
    standing: Outline  # 立っている姿の輪郭
    fallen: Outline  # 倒れた姿の輪郭


@dataclass(frozen=True)
class _Frame:
    spacing: tuple[float, float]
    states: tuple[str, str]
    tagged: tuple[bool, bool]
    seen: int


@dataclass(frozen=True)
class _Models:
    """状態ごとの、ランプの見本と輪郭。"""

    median: Mapping[tuple[int, int, str], Image]
    spread: Mapping[tuple[int, int, str], Floats]
    outline: Outline

    @cached_property
    def masked(self) -> dict[tuple[int, int, str], tuple[Image, Image, int]]:
        """輪郭の内側だけを比べるための、(3色ぶんの型, 型の中の見本, 画素数)。"""
        out: dict[tuple[int, int, str], tuple[Image, Image, int]] = {}
        for key, outline in self.outline.items():
            g = (outline > 0.9).astype(np.uint8) * 255
            mask = cv2.merge((g, g, g)).astype(np.uint8)
            median = cv2.bitwise_and(self.median[key], mask).astype(np.uint8)
            out[key] = mask, median, int(np.count_nonzero(mask))
        return out


def warp(im: Image, side: int, index: int, spacing: float) -> Image:
    k = CROP / (1.25 * spacing)
    x = lamp_center(side, index, spacing)
    m = np.array(
        [[k, 0, CROP / 2 - x * k], [0, k, CROP / 2 - CENTER_Y * k]],
        np.float32,
    )
    return cv2.warpAffine(im, m, (CROP, CROP), flags=cv2.INTER_AREA).astype(
        np.uint8
    )


def _largest(mask: NDArray[np.generic]) -> Image:
    _, lab, st, _ = cv2.connectedComponentsWithStats(
        mask.astype(np.uint8), connectivity=4
    )
    if len(st) < 2:
        return np.zeros(mask.shape, np.uint8)
    return (lab == int(st[1:, 4].argmax()) + 1).astype(np.uint8)


def _collect(
    bands: Mapping[int, Image],
    lamps: Sequence[Lamps | None],
    squad: Sequence[SquadState],
) -> dict[tuple[int, int, str], Floats]:
    """状態ごとの、ランプの切り出し。bands は、コマの番号 → 帯の画像。"""
    strips: list[tuple[Image, int, str, int]] = []
    j = -1
    for n, band in sorted(bands.items()):
        while j + 1 < len(squad) and squad[j + 1].t <= n / RATE:
            j += 1
        found = lamps[n]
        if j < 0 or found is None:
            continue
        us, them = squad[j].us, squad[j].them
        if us is None or them is None:
            continue
        full = np.zeros((BAND[3], WIDTH, 3), np.uint8)
        full[:, BAND[0] : BAND[2]] = band
        for side, states in enumerate((us[::-1], them)):
            read = found.shares[side].argmax(-1)
            if all(read[i] == "1xS".index(states[i]) for i in range(4)):
                strips.append((full, side, states, found.spacing[side]))
    if not strips:
        raise DecorationError("イカランプの見本を作れません")
    core = (slice(25, 105), slice(30, 90))
    # 読み取りの間隔は粗いので、できた見本に1pxずつ合わせ直して作り直す
    for turn in range(3):
        groups: dict[tuple[int, int, str], list[Image]] = defaultdict(list)
        for full, side, states, s in strips:
            for i in range(4):
                key = side, i, states[i]
                groups[key].append(warp(full, side, i, s))
        if turn == 2:
            break
        median = {
            k: np.median(np.array(v[:: max(1, len(v) // 80)]), 0)
            for k, v in groups.items()
        }
        middle = {
            k: v[core].astype(np.float32).copy() for k, v in median.items()
        }

        def refit(strip: tuple[Image, int, str, int]) -> int:
            full, side, states, s = strip
            use = [i for i in range(4) if states[i] != "S"]
            if not use:
                return s

            def cost(spacing: int) -> float:
                return sum(
                    cv2.norm(
                        warp(full, side, i, spacing)[core].astype(np.float32),
                        middle[side, i, states[i]],
                        cv2.NORM_L1,
                    )
                    / middle[side, i, states[i]].size
                    for i in use
                )

            return min(range(s - 6, s + 7), key=cost)

        with ThreadPoolExecutor(_THREADS) as threads:
            spacings = threads.map(refit, strips)
            strips = [
                (q[0], q[1], q[2], s)
                for q, s in zip(strips, spacings, strict=True)
            ]
    return {
        k: np.array(v[:: max(1, len(v) // 150)], np.float32)
        for k, v in groups.items()
    }


def _own_body(median: Image) -> tuple[NDArray[np.bool_], int, Array]:
    """チーム色の画素から起こした体の形と、中心のずれ、体の色。"""
    y, x = np.mgrid[0:CROP, 0:CROP]
    med = median.astype(int)
    # 体の色は、ブキの掛からない裾から取る
    own = np.median(med[104:108, 45:75].reshape(-1, 3), 0)
    near = np.abs(med - own).max(-1) < 60
    g = (near & (x > 11) & (x < 109) & (y > 8) & (y < 113)).astype(np.uint8)
    g = cv2.morphologyEx(g, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    hem = [
        (q.min() + q.max()) / 2
        for q in (np.where(row)[0] for row in g[98:107])
        if len(q)
    ]
    if not hem:
        raise DecorationError("イカランプの形を読めません")
    off = round(float(np.median(hem)) - 60)
    return g > 0, off, own


def _outlines(
    groups: Mapping[tuple[int, int, str], Floats], bodies: tuple[Image, Image]
) -> _Models:
    """ランプの輪郭（ブキ・バッジ・×を含む）。後ろの帯は含めない。"""
    y, x = np.mgrid[0:CROP, 0:CROP]
    inside = (x > 9) & (x < 111) & (y > 8) & (y < 113)
    median = {k: np.median(a, 0).astype(np.uint8) for k, a in groups.items()}
    spread = {
        k: np.median(np.abs(a - np.median(a, 0)), 0).mean(-1)
        for k, a in groups.items()
    }
    squid, octopus = bodies
    wide = cv2.dilate(squid, np.ones((5, 5), np.uint8))
    shoulder = cv2.erode(
        ((octopus > 0) & (wide == 0)).astype(np.uint8),
        np.ones((3, 3), np.uint8),
    )
    out: dict[tuple[int, int, str], Floats] = {}
    for key, med8 in median.items():
        side, i, state = key
        alive = median.get((side, i, "1"))
        if state == "S" or alive is None:
            continue
        _, off, own = _own_body(alive)
        gap = (np.roll(shoulder, off, 1) > 0) & (y < 45)
        # 頭の肩の部分がチーム色ならタコ
        near = np.abs(alive.astype(int) - own).max(-1) < 40
        shape = octopus if near[gap].mean() > 0.4 else squid
        body = np.roll(shape, off, 1) > 0
        med, dev = med8.astype(int), spread[key]
        backdrop = np.median(med[:8].reshape(-1, 3), 0)
        far = np.abs(med - backdrop).max(-1) > 40
        steady = dev < 0.2 * np.median(dev[:14])
        band = (y > 60) & (y < 103)
        gear = np.where(band, med.min(-1) > 52, steady & far) & inside
        # 帯の上下の縁（横の細い線）を拾わない
        gear = cv2.morphologyEx(
            gear.astype(np.uint8), cv2.MORPH_OPEN, np.ones((6, 3), np.uint8)
        )
        g = cv2.morphologyEx(
            _largest(body | (gear > 0)),
            cv2.MORPH_CLOSE,
            np.ones((3, 3), np.uint8),
        )
        out[key] = blur(g, 0.8)
    return _Models(median, spread, out)


def _crosses(models: _Models) -> dict[tuple[int, int, str], Floats]:
    """倒れたランプ（黒い体と×）の輪郭。色が動かない画素だけを採る。"""
    y = np.mgrid[0:CROP, 0:CROP][0]
    # ランプの後ろの黒い帯も動かないので、ここは元の輪郭で切る
    band = (y > 62) & (y < 106)
    out: dict[tuple[int, int, str], Floats] = {}
    for key, outline in models.outline.items():
        if key[2] != "x":
            continue
        v = (outline > 0.5).astype(np.uint8)
        dev = models.spread[key].astype(np.float32)
        still = blur(dev, 0.8) < 22
        still &= cv2.dilate(v, ellipse(15)) > 0
        q = np.where(band, still & (cv2.erode(v, ellipse(5)) > 0), still)
        q = q | (cv2.erode(v, ellipse(17)) > 0)
        q = _largest(
            cv2.morphologyEx(q.astype(np.uint8), cv2.MORPH_OPEN, ellipse(5))
        )
        edges, _ = cv2.findContours(
            q, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
        )
        filled = np.zeros_like(q)
        cv2.fillPoly(filled, edges, (1,))
        out[key] = blur(cv2.erode(filled, ellipse(3)), 0.8)
    return _trim(out)


def _trim(
    shapes: dict[tuple[int, int, str], Floats],
) -> dict[tuple[int, int, str], Floats]:
    """背景まで拾った輪郭は、きれいな輪郭を重ねた形の中に刈り込む。"""
    bad = {
        k
        for k, v in shapes.items()
        if (v[:, :6] > 0.5).any() or (v[:, -6:] > 0.5).any()
    }
    good = [v for k, v in shapes.items() if k not in bad]
    if not good:
        return shapes
    limit = np.max(good, 0)
    return {
        k: np.minimum(v, limit) if k in bad else v for k, v in shapes.items()
    }


def _letters(shares: Array) -> str:
    """1チームの状態。? は×ではない、- はどちらとも言えない。"""
    out = ""
    for k in np.asarray(shares):
        if k.max() >= 0.35:
            out += "1xS"[int(k.argmax())]
        else:
            out += "?" if k[1] < 0.1 else "-"
    return out


def _fit(
    im: Image, models: _Models, side: int, states: str, near: int
) -> float:
    """ランプの間隔。見本といちばん合う値を1px刻みで選ぶ。"""
    # 満タンと読めないランプは、見本と比べない
    keys = [
        (side, i, "x" if c == "x" else "1")
        for i, c in enumerate(states)
        if c not in "S?-"
    ]
    masks = [(k[1], models.masked[k]) for k in keys if k in models.outline]
    if not masks or not all(size for _, (_, _, size) in masks):
        return float(near)

    def error(spacing: int, limit: float) -> float:
        """見本との差の合計。limit を超えたら、残りのランプは見ない。"""
        total = 0.0
        for i, (mask, median, size) in masks:
            inside = cv2.bitwise_and(warp(im, side, i, spacing), mask)
            total += cv2.norm(inside, median, cv2.NORM_L1) / size
            if total > limit:
                break
        return total

    # 当たりを付けた間隔から測ると、早く打ち切れる
    first = max(70, near)
    best = error(first, 1e9), first
    for s in range(max(70, near - 9), near + 10):
        if s != first:
            best = min(best, (error(s, best[0]), s))
    return float(best[1])


def _tagged(im: Image, side: int, spacing: float) -> bool:
    """いちばん外のランプの隣に「リード！」札が出ているか。"""
    x = lamp_center(side, 0, 0) + (2 * side - 1) * 3.6 * spacing
    a, b = (x - 130, x) if side == 0 else (x, x + 130)
    c = im[45:100, max(0, int(a)) : int(b)].astype(int)
    lime = (
        (c[..., 1] > 190)
        & (c[..., 2] > 130)
        & (c[..., 0] < 140)
        & (c[..., 1] > c[..., 2])
    ).mean()
    dark = (c.max(-1) < 60).mean()
    return bool(lime > 0.35 and 0.08 < dark < 0.45)


def scan_lamps(
    path: Path,
    ink: Array,
    models: _Models,
    overtime: Sequence[Span],
    start: float,
    count: int,
    gate: Gate,
) -> list[_Frame | None]:
    out: list[_Frame | None] = []
    frames = read_frames(
        path,
        fps=FPS,
        start=start - 0.004,
        count=count,
        hwaccel=HARDWARE,
        threads=1,
        box=(0, 0, WIDTH, BAND[3]),  # 外側の「リード！」札まで読む
        gate=gate,
    )
    for n, f in enumerate(frames):
        t = start + n / FPS
        # 延長中は、時計の数字の代わりに「延長中！」が出る
        late = any(a <= t < b for a, b in overtime)
        band = f[:, BAND[0] : BAND[2]]
        found = read_lamps(band, ink, needs_clock=not late)
        if found is None:
            out.append(None)
            continue
        us, them = (_letters(found.shares[side]) for side in (0, 1))
        near = found.spacing
        out.append(
            _Frame(
                (
                    _fit(f, models, 0, us, near[0]),
                    _fit(f, models, 1, them, near[1]),
                ),
                (us, them),
                (_tagged(f, 0, near[0]), _tagged(f, 1, near[1])),
                int((found.shares.max(-1) >= 0.35).sum()),
            )
        )
    return out + [None] * (count - len(out))


def read_lamp_track(
    path: Path,
    bands: Mapping[int, Image],
    lamps: Sequence[Lamps | None],
    ink: Array,
    squad: Sequence[SquadState],
    maps: Sequence[Span],
    overtime: Sequence[Span],
    seconds: float,
    assets: DecorationAssets,
    pool: Executor,
    gate: Gate,
) -> LampTrack:
    lamp = assets.templates("lamps")
    bodies = (np.asarray(lamp["squid"]), np.asarray(lamp["octopus"]))
    models = _outlines(_collect(bands, lamps, squad), bodies)
    total = round(seconds * FPS)
    jobs = [
        pool.submit(
            scan_lamps,
            path,
            ink,
            models,
            overtime,
            first / FPS,
            min(_CHUNK, total - first),
            gate,
        )
        for first in range(0, total, _CHUNK)
    ]
    rows = [row for job in jobs for row in job.result()]
    body = np.maximum(*bodies).astype(np.float32)
    # 見本が少ないと輪郭に穴が開くので、体の形を足してインクを掛けない
    standing = {
        k: np.maximum(v, body)
        for k, v in models.outline.items()
        if k[2] == "1"
    }
    return _track(rows, maps, standing, _crosses(models))


def _smooth(v: Floats, size: int) -> Floats:
    out = cv2.blur(
        v.reshape(-1, 1).astype(np.float32),
        (1, size),
        borderType=cv2.BORDER_REPLICATE,
    )
    return out.ravel().astype(np.float32)


def _track(
    rows: Sequence[_Frame | None],
    maps: Sequence[Span],
    standing: Outline,
    fallen: Outline,
) -> LampTrack:
    n = len(rows)
    ts = np.arange(n) / FPS
    # 地図の画面には上部のランプが無い。区間の端は0.1秒ほどずれる
    mapped = np.zeros(n, bool)
    for a, b in maps:
        mapped |= (ts >= a - _MAP_PAD) & (ts < b + _MAP_PAD)
    got = np.array([r is not None and r.seen >= _SEEN for r in rows]) & ~mapped
    if not got.any():
        raise DecorationError("イカランプを読めません")
    visible = got.copy()
    for i in np.where(~got)[0]:  # ×が横切って、一瞬だけ読めないところ
        visible[i] = (
            not mapped[i]
            and rows[i] is not None
            and got[max(0, i - 12) : i].any()
            and got[i : i + 12].any()
        )
    index = np.where(got)[0]
    frames = [r for i in index if (r := rows[i]) is not None]
    spacing, tag = np.zeros((n, 2)), np.zeros((n, 2))
    dead = np.zeros((n, 2, 4), bool)
    for side in (0, 1):
        v = np.interp(ts, ts[got], [f.spacing[side] for f in frames])
        v = np.array(
            [np.median(v[max(0, i - 5) : i + 6]) for i in range(n)],
            np.float32,
        )
        spacing[:, side] = cv2.GaussianBlur(
            v.reshape(-1, 1), (1, 13), 2.5, borderType=cv2.BORDER_REPLICATE
        ).ravel()
        w = np.interp(ts, ts[got], [float(f.tagged[side]) for f in frames])
        tag[:, side] = _smooth((_smooth(w, 61) > 0.5).astype(np.float32), 21)
        for i in range(4):
            letters = np.array([f.states[side][i] for f in frames])
            dead[:, side, i] = _dead(letters, index, n)
    return LampTrack(
        visible,
        spacing,
        tag,
        dead,
        _bursts(visible, dead, ts),
        standing,
        fallen,
    )


def _dead(
    letters: NDArray[np.str_], index: NDArray[np.intp], n: int
) -> NDArray[np.bool_]:
    """毎コマ倒れているか。

    倒れるときは×の光が満タンと読まれるので、続く16コマに生存が無く、半分が
    ×ならよい。復活は、生きた姿が読めたときだけ、続く12コマの6割で決める。
    """
    sure = letters != "-"
    w, at = letters[sure], index[sure]
    x = w == "x"
    now = bool(x[:15].mean() > 0.5) if len(x) else False
    keep = np.full(n, -1)
    for c, f in enumerate(at):
        if not now:
            falls = x[c : c + 16].mean() >= 0.5
            if x[c] and falls and not (w[c : c + 16] == "1").any():
                now = True
        elif not x[c]:
            rises = (~x[c : c + 12]).mean() >= 0.6
            if rises and np.isin(w[c : c + 12], ("1", "S")).sum() >= 3:
                now = False
        keep[f] = now
    for f in range(1, n):
        if keep[f] < 0:
            keep[f] = keep[f - 1]
    return keep > 0


def _bursts(
    visible: NDArray[np.bool_], dead: NDArray[np.bool_], ts: Floats
) -> dict[Key, tuple[LampBurst, ...]]:
    out: dict[Key, tuple[LampBurst, ...]] = {}
    for side in (0, 1):
        for i in range(4):
            found: list[LampBurst] = []
            fell, live = -_FAR, None
            down = dead[:, side, i]
            for f in np.where(visible)[0]:
                t, back = float(ts[f]), f > 0 and not visible[f - 1]
                if down[f] and (f == 0 or not down[f - 1]):
                    fell = t if f else -_FAR
                if down[f] and live is None:
                    if t - fell < 0.05 and not back:
                        live = LampBurst(t + _HIT, "hit", 1e9)
                    else:
                        still = back or f == 0
                        live = LampBurst(t, "still" if still else "soft", 1e9)
                elif not down[f] and live is not None:
                    found.append(LampBurst(live.start, live.kind, t))
                    live = None
            if live is not None:
                found.append(live)
            out[side, i] = _joined(found)
    return out


def _joined(found: Sequence[LampBurst]) -> tuple[LampBurst, ...]:
    """ごく短い途切れはつなぐ。"""
    out: list[LampBurst] = []
    for b in found:
        if out and b.start - out[-1].end < 0.4 and b.kind != "hit":
            out[-1] = LampBurst(out[-1].start, out[-1].kind, b.end)
        elif b.end > b.start:
            out.append(b)
    return tuple(out)
