"""毎秒5コマの通し読み。時計・ゲージ・通知・デス・撃破の段数を取る。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from ..media import SCAN_FPS
from .count_badges import read_counts
from .matching import (
    Array,
    Image,
    brightest,
    crop,
    darkest,
    similarity,
)

RATE = SCAN_FPS["hud"]
COUNT_TEMPLATES = ("templates_rules", "templates")
_CLOCK = (900, 44, 1020, 108)
_GAUGE = (1670, 14, 1890, 234)
_NOTICE = (480, 272, 1440, 362)
_FEED = (700, 780, 1244, 1060)
_NOTICE_WHITE, _FEED_WHITE = 205, 150  # 白い文字だけを残す明るさ
_CELLS = ((16, 40), (55, 79), (79, 103))  # 時計の 分・十の秒・一の秒
_SLOTS = (210, 144, 78, 12)  # 撃破通知の段。下から順に積まれる
# 「第Nカンモン」の数字の左端
_ORDINAL = {
    "を突破した": 202,
    "に到着された": 157,
    "に到着した": 194,
    "を突破された": 164,
}


@dataclass(frozen=True)
class HudFrame:
    clock: int | None  # 残り秒
    overtime: bool
    gauge: float | None  # 自分のスペシャルゲージ 0〜1
    notice: str | None
    dead: bool
    map: bool
    # 撃破通知の下の段から順に、「をたおした！」の (縦, 横)。隠れていれば None
    feed: tuple[tuple[int, int] | None, ...]

    @property
    def shows_hud(self) -> bool:
        return self.gauge is not None


@dataclass(frozen=True)
class HudScan:
    frames: list[HudFrame]
    counts: Mapping[str, list[tuple[float, int]]]
    feeds: dict[int, Array]  # 撃破通知のあるコマの、白い画素（packbits）

    def add(
        self,
        i: int,
        f: Image,
        rule: str,
        ink: Array,
        reader: HudReader,
        z: Mapping[str, Array],
    ) -> None:
        """録画の先頭から i コマ目を読む。"""
        row = reader.read(f)
        self.frames.append(row)
        if row.feed:
            self.feeds[i] = np.packbits(np.asarray(feed_mask(f)), axis=1)
        if row.shows_hud:
            seen = {k: v for k, v, _ in read_counts(f, rule, z, ink)}
            for side, value in seen.items():
                self.counts[side].append((i / RATE, value))


class HudReader:
    """見本を持ち、1コマの表示を読む。"""

    def __init__(self, hud: Mapping[str, Array], base: Mapping[str, Array]):
        self._clock = [np.asarray(t) for t in np.asarray(hud["clock"])]
        self._notices = {
            k.removeprefix("notice_"): np.asarray(t)
            for k, t in hud.items()
            if k.startswith("notice_")
        }
        self._ordinals = [np.asarray(hud[f"ord{d}"]) for d in (1, 2, 3)]
        self._icon = np.asarray(hud["icon"], np.float32)
        self._defeated = (np.asarray(base["feed"]) > 150).astype(np.float32)
        self._base = base
        a = np.radians(np.arange(2, 270, 1.0))
        r = np.arange(66, 77, 2.0)
        self._ring = (
            (107 - np.outer(r, np.cos(a))).astype(int),
            (107 + np.outer(r, np.sin(a))).astype(int),
        )

    def read(self, f: Image) -> HudFrame:
        clock = crop(f, _CLOCK)
        on_map = self._shows(f, "map")
        overtime = shows_overtime(clock) and on_map < 0.6
        visible = on_map < 0.6 and (overtime or shows_clock(clock))
        return HudFrame(
            clock=self._read_clock(clock),
            overtime=overtime,
            # 時計が見えない画面（暗転・マップ・Finish）ではHUDを読まない
            gauge=self._read_gauge(crop(f, _GAUGE)) if visible else None,
            notice=self._read_notice(
                darkest(crop(f, _NOTICE)) > _NOTICE_WHITE
            ),
            dead=self._shows(f, "dead") > 0.8 or self._shows(f, "down") > 0.75,
            map=on_map > 0.8,
            feed=self._read_feed(feed_mask(f)),
        )

    def _shows(self, f: Image, key: str) -> float:
        return similarity(crop(f, self._base[f"{key}_r"]), self._base[key])

    def _read_clock(self, c: Image) -> int | None:
        if not shows_clock(c):
            return None
        g = cv2.copyMakeBorder(
            brightest(c)[5:55], 0, 0, 0, 4, cv2.BORDER_REPLICATE
        ).astype(np.float32)
        best = []
        for a, b in _CELLS:  # 文字の幅で中心が動くので、少しずらして合わせる
            s = [similarity(g[:, a - 4 : b + 4], t) for t in self._clock]
            best.append((max(s), int(np.argmax(s))))
        if min(q[0] for q in best) < 0.85 or best[1][1] > 5:
            return None
        return best[0][1] * 60 + best[1][1] * 10 + best[2][1]

    def _read_gauge(self, c: Image) -> float | None:
        p = c[self._ring].astype(int)  # 半径 × 角度
        hi = p.max(2).mean(0)
        inner = c[62:152, 55:63].max(2)  # 円盤の左内側は常に黒
        if np.median(inner) > 75:
            return None
        # 目盛りの仕切りを埋める
        lit = cv2.dilate(
            (hi > 165).astype(np.uint8)[None], np.ones((1, 9), np.uint8)
        )[0]
        n = int(np.argmin(lit)) if not lit.all() else len(lit)
        # 途中から飛び飛びに明るいのは、別の物が重なっている
        if n < len(lit) and lit[n:].mean() > 0.15:
            return None
        if n >= len(lit) - 6:
            return 1.0
        return max(0, n - 4) / (len(lit) - 4)

    def _read_notice(self, m: Array) -> str | None:
        """中央の通知。白い画素の重なりで決め、僅差なら None。"""
        mask = np.asarray(m, bool)
        if not 2500 < int(mask.sum()) < 32000:
            return None
        shifted = [np.roll(mask, d, 1) for d in (-2, 0, 2)]
        s = sorted(
            (
                (max(_overlap(q, t) for q in shifted), k)
                for k, t in self._notices.items()
            ),
            reverse=True,
        )
        if s[0][0] < 0.62 or s[0][0] - s[1][0] < 0.05:
            return None
        name = s[0][1]
        if name.startswith("第"):  # 数字だけ違う通知は、数字を比べ直す
            x = _ORDINAL[name.removeprefix("第1カンモン")]
            q = [
                max(
                    _overlap(mask[:, x + d : x + d + 60], o)
                    for d in range(-6, 7)
                )
                for o in self._ordinals
            ]
            name = name.replace("1", str(int(np.argmax(q)) + 1))
        return name

    def _read_feed(self, m: Array) -> tuple[tuple[int, int] | None, ...]:
        """撃破の通知。マップを開いても隠れない左端のアイコンで数える。"""
        g = np.asarray(m).astype(np.float32)
        out: list[tuple[int, int] | None] = []
        for y in _SLOTS:
            top = max(0, y - 6)
            if similarity(g[top : y + 51, 12:68], self._icon) < 0.75:
                break
            _, v, _, at = cv2.minMaxLoc(
                cv2.matchTemplate(
                    g[top : y + 56], self._defeated, cv2.TM_CCOEFF_NORMED
                )
            )
            out.append((top + at[1], at[0]) if v > 0.72 else None)
        return tuple(out)


def feed_mask(f: Image) -> Array:
    return darkest(crop(f, _FEED)) > _FEED_WHITE


def victim_name(packed: Array, at: tuple[int, int]) -> Array:
    """通知のうち、倒した相手の名前だけを左詰めにした白黒の画像。"""
    m = np.unpackbits(np.asarray(packed, np.uint8), axis=1).astype(bool)
    y, x = at
    c = m[max(0, y - 2) : y + 38, 105 : max(106, x - 4)]
    out = np.zeros((40, 320), bool)
    cols = np.flatnonzero(c.any(0))
    if len(cols):
        c = c[:, cols[0] : cols[-1] + 1][:, :320]
        out[: c.shape[0], : c.shape[1]] = c
    return out


def _overlap(a: Array, b: Array) -> float:
    x, y = np.asarray(a, bool), np.asarray(b).astype(bool)
    return float((x & y).sum() / max(1, (x | y).sum()))


def shows_clock(c: Image) -> bool:
    """黒い札に明るい文字が出ているか。"""
    g = brightest(c)[8:52].astype(np.float32)
    return bool((g < 60).mean() >= 0.5 and (g > 190).mean() >= 0.08)


def shows_overtime(c: Image) -> bool:
    """時計の代わりに橙の「延長中！」が出ているか。"""
    k = c.astype(int)
    orange = (
        (k[..., 2] > 190)
        & (k[..., 1] > 60)
        & (k[..., 1] < 150)
        & (k[..., 0] < 70)
    )
    return bool(orange.mean() > 0.18)


def shows_game(f: Image) -> bool:
    c = crop(f, _CLOCK)
    return shows_clock(c) or shows_overtime(c)


def join_hud(scans: Sequence[HudScan]) -> HudScan:
    """区切って読んだものを、時刻の順につなぐ。"""
    return HudScan(
        [f for s in scans for f in s.frames],
        {k: [q for s in scans for q in s.counts[k]] for k in ("us", "them")},
        {i: m for s in scans for i, m in s.feeds.items()},
    )
