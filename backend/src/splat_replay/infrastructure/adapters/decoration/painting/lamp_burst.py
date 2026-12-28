"""倒れたイカランプの後ろで、倒した側のインクが弾ける。"""

from __future__ import annotations

from functools import lru_cache

import cv2
import numpy as np

from splat_replay.domain.models.match_reading import MatchReading

from ..assets import DecorationAssets
from ..media import WIDTH
from ..reading.lamps import (
    CENTER_Y,
    CROP,
    FPS,
    BurstKind,
    Key,
    LampTrack,
)
from ..reading.squad import lamp_center
from .compositing import (
    Color,
    Floats,
    Image,
    blur,
    ease,
    ellipse,
    mix,
    triple,
)

_BACK = 0.28  # 引っこむ秒数
_H = 280  # 加工してよい高さ
_BAND = 130  # ランプのある高さ
_CY = 70
_FAR = 99.0
_SPREAD = 36  # インクの縁と陰影のぼかしが届く高さ
_BEAD = 0.42  # 当たった瞬間の粒が飛ぶ秒数
# エリアの札（左, 上, 右, 下）。内側へ14px縮めてから、角を丸める
_ZONE_BADGES = (
    (794, 128, 906, 210),
    (912, 130, 1009, 244),
    (1016, 128, 1129, 210),
    (826, 214, 912, 262),
    (1004, 214, 1100, 262),
)
Room = tuple[float, float, float, float]  # 左・上・右・下に出てよい長さ


def _pop(u: float, over: float) -> float:
    """0→1。行き過ぎてから戻る。"""
    if u <= 0:
        return 0.0
    if u >= 1.2:
        return 1.0
    swing = over * np.exp(-u / 0.09) * np.cos(u * 16)
    return float(min(1, u / 0.07) * (1 + swing))


@lru_cache(4)
def _ink(color: Color) -> Floats:
    """エリアの札と同じ、丸い泡がうっすら浮くインク。"""
    w, h = WIDTH, _H
    g = np.zeros((h * 2, w * 2), np.float32)
    rng = np.random.default_rng(7)
    for _ in range(w * h // 260):
        at = int(rng.integers(w * 2)), int(rng.integers(h * 2))
        r = int(rng.integers(5, 17))
        x0, y0 = max(0, at[0] - r - 2), max(0, at[1] - r - 2)
        part = g[y0 : at[1] + r + 3, x0 : at[0] + r + 3]
        b = np.zeros(part.shape, np.float32)
        cv2.circle(b, (at[0] - x0, at[1] - y0), r, (1,), -1, cv2.LINE_AA)
        np.maximum(part, b * rng.uniform(0.3, 1), out=part)
    g = cv2.resize(blur(g, 1.6), (w, h), interpolation=cv2.INTER_AREA)
    g = g[..., None] * 0.17
    return np.array(color, np.float32) * (1 - g) + 255 * g


@lru_cache(2)
def _always_front(on_area: bool) -> Floats:
    """必ず手前に残す物。エリアの札、または進行線とカウント。"""
    g = np.zeros((_H, WIDTH), np.uint8)
    if on_area:
        for x0, y0, x1, y1 in _ZONE_BADGES:
            cv2.rectangle(g, (x0 + 14, y0 + 14), (x1 - 14, y1 - 14), (1,), -1)
        g = cv2.dilate(g, ellipse(29)).astype(np.uint8)
    else:
        g[127:] = 1
    return np.maximum(np.zeros_like(g, np.float32), blur(g, 0.8))


def _dot(g: Floats, x: float, y: float, r: float) -> None:
    at = (int(x * 16), int(y * 16))
    cv2.circle(g, at, max(1, int(r * 16)), (1,), -1, cv2.LINE_AA, 4)


def _splat(
    g: Floats,
    key: Key,
    x: float,
    s: float,
    room: Room,
    age: float,
    kind: BurstKind,
    gone: float,
    t: float,
) -> None:
    """g に1つ描く。すべて間隔 s に比例させ、置ける広さに合わせて細らせる。

    gone は引っこみ始めてからの秒（まだなら負）。
    """
    rng = np.random.default_rng(40 + 10 * key[0] + key[1])
    if kind == "hit":
        grow, jet = _pop(age, 0.16), _pop(age - 0.015, 0.45)
    else:
        grow = jet = ease(age / 0.35)
    if gone >= 0:
        grow *= 1 - ease(gone / _BACK)
        jet *= 1 - ease(gone / (_BACK * 0.6))
    if grow <= 0.02:
        return
    low = room[3] < 60

    def cap(c: float, sn: float) -> float:
        """その向きに出てよい長さ。"""
        across = room[2] if c > 0 else room[0]
        along = room[3] if sn > 0 else room[1]
        return min(across / max(abs(c), 1e-3), along / max(abs(sn), 1e-3))

    body = 0.6 * s * grow
    phase = rng.uniform(0, 6.28, 2)
    outline = []
    for a in np.linspace(0, 2 * np.pi, 72, endpoint=False):
        c, sn = float(np.cos(a)), float(np.sin(a))
        wave = 0.05 * np.sin(3 * a + phase[0])
        wave += 0.04 * np.sin(5 * a + phase[1])
        limit = cap(c, sn) * (0.8 if low and sn > 0.5 else 0.93)
        r = min(body * (1 + wave), limit)
        outline.append([(x + r * c) * 16, (_CY + r * sn) * 16])
    cv2.fillPoly(g, [np.array(outline).astype(np.int32)], (1,), cv2.LINE_AA, 4)
    count = 10
    for i in range(count):
        a = 2 * np.pi * (i + rng.uniform(-0.28, 0.28)) / count + phase[0]
        c, sn = float(np.cos(a)), float(np.sin(a))
        want = s * (0.66 + 0.155 * rng.uniform(0.75, 1.5))
        fat = s * rng.uniform(0.055, 0.085)
        beads, off = rng.uniform(1.18, 1.4), rng.uniform(0, 6.28)
        down = sn > 0.45
        limit = cap(c, sn) * (rng.uniform(0.86, 1) if down and low else 1)
        if down:  # 下向きは、時間をかけて垂れる
            want *= 1 + 0.12 * (ease(age / 1.4) if kind != "still" else 1)
        z = min(want * jet, limit - fat * 1.25)
        z *= 1 + 0.012 * np.sin(t * 2.6 + off)
        root = body * 0.8
        if z > root:
            for u in np.linspace(0, 1, 14):
                r = root + (z - root) * u
                w = fat * (2.3 * (1 - u) ** 1.6 + 0.62 + 0.5 * u**5)
                _dot(g, x + r * c, _CY + r * sn, w)
        far = want * beads * jet
        if far + fat < limit and i % 2 == 0:
            _dot(g, x + far * c, _CY + far * sn, fat * 0.85)
        if kind == "hit" and 0 < age < _BEAD and gone < 0:
            left = 1 - age / _BEAD
            fly = s * (0.55 + 0.95 * (1 - left**2.2) * rng.uniform(0.7, 1.2))
            r = fat * 1.15 * left**0.6
            if fly + r < limit:
                _dot(
                    g,
                    x + fly * np.cos(a + 0.25),
                    _CY + fly * np.sin(a + 0.25),
                    r,
                )


class LampBurstPainter:
    def __init__(
        self, assets: DecorationAssets, match: MatchReading, track: LampTrack
    ) -> None:
        self.match = match
        self.track = track
        plate = np.asarray(assets.templates("lamps")["plate"])
        self._plate = blur(plate.astype(np.float32) / 255, 0.7)
        self._lamps = lru_cache(4)(self._shapes)

    def paint(self, im: Image, t: float) -> None:
        """ほかの演出より前に描く。ランプと時計は手前に残す。"""
        m, track = self.match, self.track
        f = round(t * FPS)
        if (
            not m.zero <= t < m.play[1]
            or not 0 <= f < len(track.visible)
            or not track.visible[f]
        ):
            return
        front: Floats | None = None
        for side in (0, 1):
            g = np.zeros((_H, WIDTH), np.float32)
            for (at, i), bursts in track.bursts.items():
                if at != side:
                    continue
                for b in bursts:
                    if b.start <= t < b.end + _BACK:
                        x, s, room = self._place(f, side, i)
                        age = _FAR if b.kind == "still" else t - b.start
                        _splat(
                            g,
                            (side, i),
                            x,
                            s,
                            room,
                            age,
                            b.kind,
                            t - b.end,
                            t,
                        )
            if not cv2.countNonZero(g):
                continue
            if front is None:
                front = self._front(im, f)
            color = m.them if side == 0 else m.us
            _lay(im, g, color, front, _always_front(m.rule == "area"))

    def _place(self, f: int, side: int, i: int) -> tuple[float, float, Room]:
        """(中心, 間隔, 出てよい長さ)。立っているランプの周りは空ける。"""
        track = self.track
        s = float(track.spacing[f, side])
        outer = s * 0.98
        if i == 3:
            outer = s * (1.02 - 0.49 * float(track.tag[f, side]))
        elif not track.dead[f, side, i + 1]:
            outer = s * 0.72
        inner = s * 0.98
        if i > 0 and not track.dead[f, side, i - 1]:
            inner = s * 0.72
        low = 110 if self.match.rule == "area" else 54
        x = lamp_center(side, i, s)
        if side == 0:
            return x, s, (outer, 68, inner, low)
        return x, s, (inner, 68, outer, low)

    def _front(self, im: Image, f: int) -> Floats:
        """手前に残す物。落ちてくる大きな×も含める。"""
        track = self.track
        fresh = [
            (side, i)
            for side in (0, 1)
            for i in range(4)
            if track.dead[f, side, i]
            and f >= 14
            and not track.dead[f - 14, side, i]
        ]
        out = self._lamps(track.spacing[f].tobytes(), track.dead[f].tobytes())
        for side, i in fresh:
            s = float(track.spacing[f, side])
            cross = _falling_cross(im, lamp_center(side, i, s), s)
            out = np.maximum(out, cross)
        full = np.zeros((_H, WIDTH), np.float32)
        full[:_BAND] = np.maximum(out, self._plate)
        return full

    def _shapes(self, spacing: bytes, fallen: bytes) -> Floats:
        """全員のランプの形。間隔と生死が同じ間は、同じ絵になる。"""
        track = self.track
        spaces = np.frombuffer(spacing, track.spacing.dtype)
        down = np.frombuffer(fallen, bool).reshape(2, 4)
        out = np.zeros((_BAND, WIDTH), np.float32)
        for side in (0, 1):
            s = float(spaces[side])
            k = CROP / (1.25 * s)
            for i in range(4):
                dead = bool(down[side, i])
                shape = track.fallen.get((side, i, "x")) if dead else None
                if shape is None:
                    shape = track.standing.get((side, i, "1"))
                if shape is None:
                    continue
                x = lamp_center(side, i, s)
                back = np.array(
                    [
                        [1 / k, 0, x - CROP / 2 / k],
                        [0, 1 / k, CENTER_Y - CROP / 2 / k],
                    ],
                    np.float32,
                )
                # 形の右側には何も無い。左を削ると、端数で画素が変わる
                right = min(WIDTH, int(x + CROP / 2 / k) + 3)
                placed = cv2.warpAffine(
                    shape, back, (right, _BAND), flags=cv2.INTER_LINEAR
                )
                np.maximum(out[:, :right], placed, out=out[:, :right])
        return out


def _falling_cross(im: Image, x: float, s: float) -> Floats:
    """倒れた直後に落ちてくる×の、黒と灰の画素。"""
    left = max(0, int(x - 1.5 * s) - 16)
    right = min(WIDTH, int(x + 1.5 * s) + 16)
    q = im[:_BAND, left:right].astype(int)
    flat = q.max(-1) - q.min(-1) < 14
    tone = q.mean(-1)
    hit = flat & (
        (q.max(-1) < 24)
        | (np.abs(tone - 168) < 14)
        | (np.abs(tone - 105) < 14)
    )
    hit &= np.abs(np.arange(left, right)[None] - x) < 1.5 * s
    opened = cv2.morphologyEx(
        hit.astype(np.uint8), cv2.MORPH_OPEN, np.ones((9, 9), np.uint8)
    )
    _, lab = cv2.connectedComponents(opened)
    core = lab[30:108, int(x - 0.4 * s) - left : int(x + 0.4 * s) - left]
    ids = np.unique(core)
    out = np.zeros((_BAND, WIDTH), np.float32)
    out[:, left:right] = blur(np.isin(lab, ids[ids > 0]), 0.7)
    return out


def _mix(im: Image, layer: Floats, a: Floats) -> None:
    out = mix(layer, im, triple(a))
    out += 0.5
    im[:] = out.clip(0, 255).astype(np.uint8)


def _lay(
    im: Image, shape: Floats, color: Color, front: Floats, keep: Floats
) -> None:
    """とろっとした厚みのインクを、front と keep の後ろに塗る。"""
    x, y, wide, high = cv2.boundingRect((shape > 0).astype(np.uint8))
    c = slice(max(0, x - 24), min(WIDTH, x + wide + 24))
    # 高さは、ぼかしが届く所まで。その外では色が変わらない
    rows = slice(max(0, y - _SPREAD), min(_H, y + high + _SPREAD))
    shape, front, keep = shape[rows, c], front[rows, c], keep[rows, c]
    a = np.clip((blur(shape, 1.8) - 0.5) * 3 + 0.5, 0, 1)
    h = blur(a, 5)
    gx, gy = cv2.Sobel(h, cv2.CV_32F, 1, 0), cv2.Sobel(h, cv2.CV_32F, 0, 1)
    light = triple(np.clip((gx + gy * 1.6) * 1.1, -1, 1))
    ink = _ink(color)[rows, c]
    ink = (
        ink
        + np.clip(light, 0, 1) * (255 - ink) * 0.7
        - np.clip(-light, 0, 1) * ink * 0.45
    )
    # ランプの暗い縁は、インクの上にだけ足す
    rim = triple(cv2.dilate(front, ellipse(7)) * 0.92)
    ink = ink * (1 - rim) + 18 * rim
    _mix(im[rows, c], ink, a * (1 - np.maximum(front, keep)))
