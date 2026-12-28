"""勝率・夢・翼の進化に付ける音。(時刻, 音, 音量) の並びにして返す。"""

from __future__ import annotations

from collections.abc import Sequence
from functools import cache

import cv2
import numpy as np
from numpy.typing import NDArray

from splat_replay.domain.services.match_dream import Dream

from .assets import SAMPLE_RATE, DecorationAssets
from .painting.standing import HIT, RUN, StandingPlan
from .painting.wings import MORPH, evolutions
from .reading.drinks import DrinkReading

Wave = NDArray[np.floating]
Cue = tuple[float, Wave, float]


def _both(x: Wave) -> Wave:
    return np.repeat(x[:, None], 2, 1).astype(np.float32)


def _times(seconds: float) -> Wave:
    return np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE


def _tone(f: Wave) -> Wave:
    return np.sin(2 * np.pi * np.cumsum(f) / SAMPLE_RATE)


def _faded(s: Wave, seconds: float, pitch: float = 1.0) -> Wave:
    """pitch 倍に高くし、頭の無音を落として、終わりを消え入らせる。"""
    s = s[np.arange(0, len(s) - 1, pitch).astype(int)]
    level = np.abs(s).max(1)
    on = int(np.argmax(level > 0.05 * level.max()))
    s = s[on : on + int(seconds * SAMPLE_RATE)].copy()
    s[-2400:] *= np.linspace(1, 0, len(s[-2400:]))[:, None]
    return s


@cache
def _rush() -> Wave:
    """両端からインクが走ってくる音。"""
    d = HIT - RUN + 0.02
    t = _times(d)
    noise = np.random.default_rng(4).normal(size=(1, len(t)))
    hiss = cv2.GaussianBlur(noise.astype(np.float32), (0, 0), 6)[0]
    x = _tone(180 + 240 * t / d) * (0.6 + 0.4 * np.sin(2 * np.pi * 17 * t))
    x = (x + hiss) * np.minimum(1, t * 30) * np.minimum(1, (d - t) * 20)
    return _both(x)


@cache
def _doze() -> Wave:
    """夢がふくらむ音。"""
    t = _times(0.7)
    wave = 1 + 0.5 * t + 0.05 * np.sin(38 * t)
    x = np.sum([_tone(f * wave) for f in (392, 494, 587)], axis=0)
    return _both(x * np.exp(-t * 4) * np.minimum(1, t * 40))


@cache
def _pop() -> Wave:
    """夢が割れる音。"""
    t = _times(0.09)
    return _both(_tone(900 * np.exp(-t * 30) + 180) * np.exp(-t * 45))


@cache
def _shatter() -> Wave:
    """翼がガラスのように砕ける音。"""
    t, r = _times(0.8), np.random.default_rng(1)
    x = r.normal(size=len(t)) * np.exp(-t * 26) * 0.6
    for _ in range(26):
        q = t - r.uniform(0, 0.35)
        ring = np.sin(2 * np.pi * r.uniform(2600, 7600) * q)
        ring *= np.exp(-np.clip(q, 0, None) * r.uniform(18, 45))
        x += (q > 0) * ring * r.uniform(0.1, 0.4)
    return _both(np.diff(x, prepend=0))


def standing_cues(
    plan: StandingPlan, splat: Wave, assets: DecorationAssets
) -> list[Cue]:
    hit = plan.start + HIT
    impact = (hit, _faded(assets.effects["impact"], 1.0), 0.17)
    if not plan.standing.total:
        return [impact]
    return [
        (plan.start + RUN, _rush(), 0.17),
        (hit - 0.02, splat, 0.3),
        impact,
    ]


def dream_cues(dreams: Sequence[Dream]) -> list[Cue]:
    out: list[Cue] = []
    for d in dreams:
        out += [(d.start - 0.1, _doze(), 0.18), (d.pop + 0.12, _pop(), 0.33)]
    return out


def wing_cues(
    drinks: DrinkReading, strikes: Sequence[float], assets: DecorationAssets
) -> list[Cue]:
    fx, out = assets.effects, list[Cue]()
    for e in drinks.mine:
        changes = evolutions(e, strikes)
        for i, t in enumerate(changes):  # 段階が上がるほど高い
            rise = _faded(fx["powerup02"], 1.0, 1.12 + 0.14 * i)
            flap = _faded(fx["flapping_wings"], 1.0)
            out += [(t, rise, 0.25), (t + MORPH, flap, 0.27)]
        if e.how != "time":
            continue
        if len(changes) < 2:
            away = _faded(fx["flapping_wings"], 1.25, 1.2)
            out.append((e.end, away, 0.27))
        elif len(changes) == 2:
            out.append((e.end, _shatter(), 0.37))
        else:
            away = _faded(fx["flapping_wings"], 1.25, 1.1)
            shine = _faded(fx["sparkle"], 1.0)
            out += [(e.end, shine, 0.3), (e.end, away, 0.17)]
    return out
