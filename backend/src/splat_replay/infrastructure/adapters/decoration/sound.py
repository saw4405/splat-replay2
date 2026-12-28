"""ゲーム音に、ソマルの効果音と実況を足す。"""

from __future__ import annotations

from collections.abc import Sequence
from functools import cache
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from splat_replay.domain.models.match_reading import MatchReading
from splat_replay.domain.services.match_climax import ClimaxPlan
from splat_replay.domain.services.match_commentary import SpokenLine
from splat_replay.domain.services.match_dream import plan_dreams

from .assets import SAMPLE_RATE, DecorationAssets
from .media import read_audio, run_tool
from .painting.character import hidden
from .painting.lineup import LineupPlan, shares
from .painting.opening import OpeningPlan
from .painting.photo import turns
from .painting.standing import StandingPlan
from .painting.wings import POP as DRINK_POP
from .photos import Photo
from .reading.drinks import DrinkReading
from .reading.special_gauge import SpecialReading
from .scene_sound import Cue, dream_cues, standing_cues, wing_cues

Wave = NDArray[np.floating]

# 声をゲーム音の全体平均+4LU・その場+3LU の大きい方に、発話中の音は-4dB
_OVER, _LOCAL, _DUCK = 4.0, 3.0, -4.0
_CEILING, _KNEE = 0.65, 0.17
_MOUTH = SAMPLE_RATE // 15
# 出来事ごとの効果音: (素材, 秒数, 音量)
_CUES = {
    "lead": (("impact", 2.0, 0.75), ("sparkle", 1.8, 0.5)),
    "lost": (("sad", 1.2, 0.5),),
    "ahead": (("impact", 2.0, 0.6), ("sparkle", 1.8, 0.4)),
    "pinch": (("sad", 1.2, 0.5),),
    "gate": (("tick", 0.9, 0.4),),
    "win": (("sparkle", 1.8, 0.5),),
}


# ドリンクの効果音: (飲んでからの秒, 素材, 秒数, 音量)
_DRINK_CUES = (
    (0.14, "open_can_of_soda", 0.5, 0.75),
    (DRINK_POP, "powerup02", 0.94, 0.6),
    (DRINK_POP + 0.12, "flapping_wings", 1.25, 0.7),
)


def mouth_shapes(x: Wave) -> tuple[int, ...]:
    """声の大きさから、1/15秒ごとの口の開き（0 閉じ・1 半開き・2 開き）。"""
    e = np.array(
        [
            np.sqrt((x[i : i + _MOUTH] ** 2).mean())
            for i in range(0, len(x), _MOUTH)
        ]
    )
    e /= np.percentile(e, 90) + 1e-9
    return tuple(0 if v < 0.18 else 1 if v < 0.55 else 2 for v in e)


def _sweep(f0: float, f1: float, d: float, curve: float = 1.0) -> Wave:
    t = np.arange(int(d * SAMPLE_RATE)) / SAMPLE_RATE
    f = f0 + (f1 - f0) * (t / d) ** curve
    return np.sin(2 * np.pi * np.cumsum(f) / SAMPLE_RATE)


@cache
def _tongue() -> Wave:
    """ピュッ（撃つ）→ ペタッ（着弾）→ シュル（戻る）→ ゴクッ。"""
    x = np.zeros(int(0.8 * SAMPLE_RATE))
    noise = np.random.default_rng(3).normal(size=int(0.03 * SAMPLE_RATE))
    for at, s, volume, decay in (
        (0, _sweep(480, 1900, 0.075), 0.5, 6),
        (0.07, _sweep(520, 150, 0.09, 0.5), 1.0, 28),
        (0.07, noise, 0.35, 120),
        (0.14, _sweep(1500, 420, 0.2), 0.28, 7),
        (0.42, _sweep(300, 120, 0.08), 0.8, 18),
        (0.52, _sweep(210, 330, 0.07), 0.55, 20),
    ):
        i, n = int(at * SAMPLE_RATE), np.arange(len(s))
        fade = np.exp(-n / SAMPLE_RATE * decay) * np.minimum(1, n / 90)
        x[i : i + len(s)] += s * volume * fade
    return np.repeat(x[:, None], 2, 1).astype(np.float32)


def _effect(assets: DecorationAssets, name: str, seconds: float) -> Wave:
    """頭の無音を落とし、終わりを消え入らせた効果音。"""
    s = assets.effects[name]
    level = np.abs(s).max(1)
    on = int(np.argmax(level > 0.05 * np.abs(s).max()))
    s = s[on : on + int(seconds * SAMPLE_RATE)].copy()
    s[-2400:] *= np.linspace(1, 0, 2400)[:, None]
    return s


def _rms(x: Wave) -> float:
    return float(np.sqrt((x**2).mean()))


def _soften(g: Wave) -> Wave:
    """音割れしないよう、大きい所だけを丸める。"""
    a = np.abs(g)
    top = _CEILING + _KNEE * np.tanh((a - _CEILING) / _KNEE)
    return np.where(a > _CEILING, np.sign(g) * top, g)


def _put(
    out: Wave,
    game: Wave,
    t: float,
    s: Wave,
    volume: float,
    limit: float,
    most: float = 5,
) -> None:
    """その場のゲーム音の大きさに合わせて、効果音を足す。"""
    i = round(t * SAMPLE_RATE)
    if not 0 <= i < len(out):
        return
    near = game[max(0, i - SAMPLE_RATE) : i + SAMPLE_RATE]
    level = max(1e-4, _rms(s[: SAMPLE_RATE // 3]))
    k = min(len(s), len(out) - i)
    gain = min(most, limit * max(0.03, _rms(near)) / level)
    out[i : i + k] += s[:k] * volume * gain


def _with_effects(
    game: Wave, match: MatchReading, assets: DecorationAssets
) -> Wave:
    g = game.copy()
    for t in match.strikes:  # 着弾は舌の音の頭から0.07秒
        _put(g, game, t - 0.07, _tongue(), 0.6, 3.0)
    heard = list(match.events) + [
        e for e in match.swings if e.kind in ("ahead", "pinch")
    ]
    for e in heard:
        for name, seconds, volume in _CUES.get(e.kind, ()):
            effect = _effect(assets, name, seconds)
            _put(g, game, e.t, effect, volume, 3.0)
    g = _soften(g).astype(np.float32)
    revived = _effect(assets, "revive", 0.9)
    for _, end in match.own_knockouts:
        if end < match.play[1]:  # 試合終了で打ち切ったものは復活ではない
            _put(g, g.copy(), end, revived, 1.0, 1.2)
    return g.clip(-1, 1)


@cache
def _bubble(pitch: float) -> Wave:
    """カウントが進むたびの水滴の音。"""
    n = int(0.07 * SAMPLE_RATE)
    x = _sweep(360 * pitch, 900 * pitch, 0.07, 1.6)
    x = x * np.exp(-np.arange(n) / SAMPLE_RATE * 34)
    x[:96] *= np.linspace(0, 1, 96)
    return np.repeat(x[:, None], 2, 1).astype(np.float32)


def _splat(assets: DecorationAssets) -> Wave:
    """飛沫の動画に入っている、インクが当たる音。"""
    x = assets.effects["splat"]
    i = int(np.argmax(np.abs(x).max(1)))
    s = x[
        max(0, i - round(0.02 * SAMPLE_RATE)) : i + round(1.1 * SAMPLE_RATE)
    ].copy()
    s *= np.exp(-np.arange(len(s)) / SAMPLE_RATE * 2.2)[:, None]
    return s / np.abs(s).max()


def _with_climaxes(
    base: Wave, game: Wave, match: MatchReading, assets: DecorationAssets
) -> Wave:
    """山場の、ためる音とはじける音。"""
    g, plan = base.copy(), ClimaxPlan(match)

    def put(t: float, s: Wave, volume: float) -> None:
        _put(g, game, t, s, volume, 3.0, most=6)

    for step in match.count_us[1:]:
        need = match.need(step.t)
        if (
            match.has_count
            and need is not None
            and 0 < need <= 10
            and match.sign(step.t) < 0
            and hidden(match, step.t) < 0.3
        ):  # 残りが減るほど高い
            put(step.t, _bubble(1 + (10 - need) * 0.09), 0.34)
    for c in (*plan.climaxes, *([plan.closing] if plan.closing else [])):
        if c.kind != "finish" and hidden(match, c.t) >= 0.3:
            continue
        put(c.t - 0.02, _splat(assets), 0.35 + 0.75 * c.power)
        if c.kind == "wipe":
            put(c.t, _effect(assets, "impact", 2.0), 0.8 * c.power)
    return _soften(g)


def _with_drinks(
    mixed: Wave, game: Wave, drinks: DrinkReading, assets: DecorationAssets
) -> Wave:
    g = mixed.copy()
    for e in drinks.mine:
        for delay, name, seconds, volume in _DRINK_CUES:
            effect = _effect(assets, name, seconds)
            _put(g, game, e.start + delay, effect, volume, 2.0)
    return _soften(g)


def _with_specials(
    mixed: Wave, game: Wave, reading: SpecialReading, assets: DecorationAssets
) -> Wave:
    g = mixed.copy()
    for m in reading.moments:
        if not m.resumed:
            effect = _effect(assets, "powerup10", 1.0)
            _put(g, game, m.full, effect, 1.65, 2.0)
        if m.how == "use":
            effect = _effect(assets, "launcher6", 2.0)
            _put(g, game, m.end + 0.16, effect, 1.47, 2.0)
    return _soften(g)


def _with_cues(mixed: Wave, game: Wave, cues: Sequence[Cue]) -> Wave:
    g = mixed.copy()
    for t, s, volume in cues:
        _put(g, game, t, s, volume, 3.0)
    return _soften(g)


def _shutter(assets: DecorationAssets) -> Wave:
    """カメラの音。尖りを丸めて持ち上げ、試合の音に埋もれないようにする。"""
    s = _effect(assets, "shutter", 0.35)
    s = s / np.abs(s).max()
    k = 1.0
    while k < 12 and _rms(np.tanh(k * s[: SAMPLE_RATE // 5])) < 0.2:
        k *= 1.1
    return np.tanh(k * s) / np.tanh(k)


def _with_photos(
    mixed: Wave,
    match: MatchReading,
    photos: Sequence[Photo],
    assets: DecorationAssets,
) -> Wave:
    """撮ったときと、勝敗画面で見せるときの「パシャッ」。"""
    g, s = mixed.copy(), _shutter(assets)
    shots = [(p.at, 0.75) for p in photos]
    if match.finish:
        shots += [(match.finish.t + u, 0.45) for u in turns(len(photos))]
    for t, volume in shots:
        i = round(t * SAMPLE_RATE)
        a, b = max(0, i - 960), min(len(g), i + round(0.35 * SAMPLE_RATE))
        if not a < i < b:
            continue
        # 鳴る瞬間だけ、周りの音を少し下げる
        q = (np.arange(a, b) - i) / SAMPLE_RATE
        dip = np.interp(q, (-0.02, 0, 0.2, 0.35), (0, 0.45, 0.45, 0))
        g[a:b] *= (1 - dip)[:, None]
        n = min(len(s), len(g) - i)
        g[i : i + n] += s[:n] * volume
    return _soften(g)


def _with_lineup(mixed: Wave, plan: LineupPlan) -> Wave:
    """並んでいる全試合の音を重ねる。音の強さは、画面に占める広さの割合。

    全画面になった後は、この試合の音だけに戻る。
    """
    n = min(len(mixed), round(plan.end * SAMPLE_RATE))
    rest = np.zeros((n, 2), np.float32)
    for path, white in plan.others:
        late = max(0.0, plan.white - white)  # 録画の始まりが遅い分
        x = read_audio(path, max(0.0, white - plan.white), n / SAMPLE_RATE)
        i = round(late * SAMPLE_RATE)
        x = x[: max(0, n - i)]
        fade = min(len(x), SAMPLE_RATE // 10)
        x[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)[:, None]
        rest[i : i + len(x)] += x
    marks = np.arange(0, n + 480, 480)
    levels = np.sqrt([shares(plan, q / SAMPLE_RATE) for q in marks])
    own, other = (
        np.interp(np.arange(n), marks, levels[:, j])[:, None] for j in (0, 1)
    )
    g = mixed.copy()
    g[:n] = _soften(g[:n] * own + rest * other)
    return g


def _with_opening(
    path: Path, mixed: Wave, plan: OpeningPlan, assets: DecorationAssets
) -> Wave:
    """録画の冒頭に、予告の音を重ねる。予告より後の音は変えない。"""
    g, n = mixed.copy(), len(mixed)
    at, hit = plan.mouth[0], plan.bite
    voice = assets.voice(plan.line)
    t = np.arange(n) / SAMPLE_RATE
    g *= (0.12 + 0.88 * np.clip((t - hit + 0.1) / 0.35, 0, 1))[:, None]
    quiet = np.ones(n)
    first = int(at * SAMPLE_RATE)
    quiet[first : first + len(voice)] = 10 ** (-6 / 20)
    quiet = np.convolve(quiet, np.ones(2400) / 2400, "same")
    ahead = read_audio(path, plan.scene.t, hit)[:n]
    order = np.arange(len(ahead))
    fade = np.minimum(order / 960, (len(ahead) - order) / 7200)
    fade = np.minimum(1, fade)[:, None]
    ref = max(0.05, _rms(ahead))
    g[: len(ahead)] += ahead * fade * quiet[: len(ahead), None]

    def add(start: float, s: Wave, volume: float) -> None:
        i = int(start * SAMPLE_RATE)
        s = (s if s.ndim == 2 else np.repeat(s[:, None], 2, 1))[: n - i]
        g[i : i + len(s)] += s * volume * ref / max(1e-4, _rms(s))

    add(0.0, _effect(assets, "impact", 2.0), 0.7)
    add(hit - 0.07, _tongue(), 1.0)
    add(at, voice, 1.6)
    seconds = at + len(voice) / SAMPLE_RATE + plan.scene.seconds + 2
    end = int(seconds * SAMPLE_RATE)
    g[:end] = _soften(g[:end])
    return g


def _loudness(x: Wave) -> float:
    """K特性をかけた平均ラウドネス（ゲートなし）。"""
    y = run_tool(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "f32le",
            "-ar",
            str(SAMPLE_RATE),
            "-ac",
            "1",
            "-i",
            "-",
            "-af",
            "highpass=f=38:p=2,treble=g=4:f=1500:t=q:w=0.7",
            "-f",
            "f32le",
            "-",
        ],
        data=x.astype("<f4").tobytes(),
    )
    power = float((np.frombuffer(y, np.float32) ** 2).mean())
    return -0.691 + 10 * float(np.log10(2 * power + 1e-12))


def mix_sound(
    path: Path,
    match: MatchReading,
    spoken: Sequence[SpokenLine],
    assets: DecorationAssets,
    seconds: float,
    *,
    opening: OpeningPlan | None = None,
    drinks: DrinkReading | None = None,
    special: SpecialReading | None = None,
    lineup: LineupPlan | None = None,
    standing: StandingPlan | None = None,
    photos: Sequence[Photo] = (),
) -> Wave:
    """録画と同じ長さの、効果音と実況を足した音。"""
    n = round(seconds * SAMPLE_RATE)
    game = read_audio(path, 0.0, seconds)[:n]
    game = np.pad(game, ((0, n - len(game)), (0, 0)))
    base = _with_effects(game, match, assets)
    base = _with_climaxes(base, game, match, assets)
    mono = game.mean(1)
    voice = np.zeros(n, np.float32)
    duck = np.zeros(n, np.float32)
    ref = _loudness(mono)
    for p in spoken:
        x, i = assets.voice(p.line.name), round(p.t * SAMPLE_RATE)
        if i < 0 or i + len(x) > n:
            continue
        here = _loudness(mono[i : i + len(x)])
        gain = max(ref + _OVER, here + _LOCAL) - _loudness(x)
        voice[i : i + len(x)] += x * 10 ** (gain / 20)
        lo = i - round(0.08 * SAMPLE_RATE)
        hi = i + len(x) + round(0.3 * SAMPLE_RATE)
        s = np.interp(np.arange(lo, hi), [lo, i, i + len(x), hi], [0, 1, 1, 0])
        a, b = max(0, lo), min(n, hi)
        duck[a:b] = np.maximum(duck[a:b], s[a - lo : b - lo])
    lowered = base * (10 ** (_DUCK * duck / 20))[:, None]
    mixed = _soften(lowered + voice[:, None])
    if drinks and drinks.mine:
        mixed = _with_drinks(mixed, game, drinks, assets)
    if special:
        mixed = _with_specials(mixed, game, special, assets)
    cues = dream_cues(plan_dreams(match))
    if drinks:
        cues += wing_cues(drinks, match.strikes, assets)
    if standing:
        cues += standing_cues(standing, _splat(assets), assets)
    if cues:
        mixed = _with_cues(mixed, game, cues)
    if photos:
        mixed = _with_photos(mixed, match, photos, assets)
    if lineup:
        mixed = _with_lineup(mixed, lineup)
    if opening:
        mixed = _with_opening(path, mixed, opening, assets)
    return mixed
