"""1コマに載せる演出のまとめ。グラフ・字幕・ソマル・デス・勝敗画面。"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image as PILImage
from PIL import ImageDraw

from splat_replay.domain.models.match_reading import (
    MatchEvent,
    MatchReading,
    Side,
    clamp,
)
from splat_replay.domain.services.match_climax import ClimaxPlan
from splat_replay.domain.services.match_commentary import (
    RESULT_CUES,
    facts_at,
)
from splat_replay.domain.services.match_dream import plan_dreams

from ..assets import DecorationAssets
from .character import Character, Mouth, hidden
from .compositing import Color, Image, back, ease, fit, over, pop, sticker
from .climax import DARK, HEAD, ClimaxPanel, graph_floor
from .headline import SHAPES, Row, headline, tidy
from ..photos import Photo
from ..props import ScenePlans
from ..reading.drinks import DrinkReading
from ..reading.special_gauge import SpecialReading
from ..reading.lamps import LampTrack
from .dream import DreamPainter
from .drink import DrinkPainter
from .ink import InkArt
from .knockout import KnockoutScene
from .lamp_burst import LampBurstPainter
from .lineup import LineupPainter, LineupPlan
from .opening import OpeningPainter, OpeningPlan
from .photo import PhotoPainter
from .result import ResultPainter
from .spawn import SpawnPainter
from .special import SpecialPainter
from .stage import Stage
from .standing import StandingPainter, StandingPlan

# うれしい句。字幕を味方の色で出す
_GLAD = frozenset(
    "start first_lead first_lead20 kill closing near10 near5 reverse "
    "reverse_big gate_us lead20 lead40 ko_us back min1 sec10 ot_lead "
    "ot_behind win win_rev adv wipe sp_us get_us stop_us pass_us wall_us "
    "ahead sp_me sp_go multi away_us alive lull_none lull_close lull_behind "
    "lull_ahead".split()
)
_GRAPH = (20, 820, 400, 242)  # 左下のグラフ（左, 上, 幅, 高さ）
_GAUGE_BAND = 260  # 右上のゲージが収まる、画面の上からの高さ
_SHUT = 2.2  # 勝敗画面が出てから、閉じ始めるまでの秒数
_TALL = 600  # 勝敗画面のソマルの見えている高さ
_WIN_CELS, _LOSE_CELS = (156, 210), (237, 290)
_ENDS = "！…？。"


@dataclass(frozen=True)
class Caption:
    start: float
    seconds: float
    text: str
    cue: str

    @property
    def end(self) -> float:
        return self.start + self.seconds + 0.25


@dataclass(frozen=True)
class Extras:
    """読めた録画にだけ付ける演出。無いものは出さない。"""

    opening: tuple[Path, OpeningPlan] | None = None
    lamps: LampTrack | None = None
    drinks: DrinkReading | None = None
    special: SpecialReading | None = None
    special_name: str | None = None
    scenes: ScenePlans | None = None
    lineup: LineupPlan | None = None
    dreams: Path | None = None  # 夢で流す映像を読む録画
    standing: StandingPlan | None = None
    photos: tuple[Photo, ...] = ()


def _split(text: str) -> tuple[str, ...]:
    """長ければ、文か読点の切れ目で2行にする。"""
    if len(text.replace("、", "")) <= 13:
        return (text.replace("、", ""),)
    half = len(text) / 2
    ends = [
        i + 1
        for i, c in enumerate(text[:-2])
        if c in _ENDS and text[i + 1] not in _ENDS
    ]
    cuts = ends
    if not ends or min(abs(q - half) for q in ends) >= len(text) * 0.3:
        cuts = ends + [i + 1 for i, c in enumerate(text[:-2]) if c == "、"]
    if not cuts:
        return (text,)
    i = min(cuts, key=lambda q: abs(q - half))
    return text[:i].replace("、", ""), text[i:].replace("、", "")


@lru_cache(8)
def _rounded(w: int, h: int) -> Image:
    q = PILImage.new("L", (w * 4, h * 4), 0)
    ImageDraw.Draw(q).rounded_rectangle(
        (0, 0, 4 * w - 1, 4 * h - 1), 56, fill=255
    )
    return cv2.resize(
        np.asarray(q), (w, h), interpolation=cv2.INTER_AREA
    ).astype(np.uint8)


def status(match: MatchReading, t: float) -> tuple[str, str]:
    """今のカウント状況（言葉, 数字）。"""
    d = match.diff(t) if match.has_count else None
    for e in match.swings:
        if not 0 <= t - e.t < 1.45:
            continue
        if e.kind == "lead":
            worst = match.worst_deficit(e.t - 0.05)
            return (f"{worst}差を", "逆転！") if worst else ("", "先手！")
        if e.kind == "lost":
            had = any(q.kind == "lead" and q.t < e.t for q in match.swings)
            return "", "逆転された" if had else "先制された"
        if e.kind == "ahead":
            return "", "優勢！"
        if e.kind == "pinch":
            return "", "ピンチ！"
    if match.overtime and t >= match.overtime[0]:
        return "", "守りきれ！" if (d or -1) > 0 else "決めきれ！"
    if not match.has_count:  # カウントが無いので、数字は作らない
        last = t > match.regular_end - 60
        if match.sign(t) > 0:
            return "", "逃げきれ！" if last else "塗り勝ち中"
        if match.sign(t) < 0:
            return "", "塗り返せ！"
        return ("ラスト", "勝負！") if last else ("さあ、", "どっち")
    if d is None:
        return "", "相手がリード"
    if d > 0:
        return "リード", f"+{d}"
    if match.sign(t) == 0:
        return "さあ、", "どっち"
    return "逆転まで", str(match.need(t))


def story(match: MatchReading, finish: MatchEvent) -> str:
    """勝敗画面の見出し。確かめられる事実だけを言う。"""
    won = finish.kind == "win"
    result = "勝ち！" if won else "負け…"
    turns = [
        e
        for e in match.swings
        if e.kind in ("lead", "lost") and e.t < finish.t
    ]
    if match.knockout:
        return "ノックアウト" + result
    facts = facts_at(match, finish.t)
    worst = facts["worst"]
    if (
        won
        and isinstance(worst, (int, float))
        and worst >= 5
        and (len(turns) > 1 or (turns and turns[-1].kind == "lost"))
    ):
        return f"{int(worst)}差から逆転勝ち！"
    if not won and any(e.kind == "lead" for e in turns):
        late = turns[-1].kind == "lead" or finish.t - turns[-1].t < 60
        return "最後に逆転負け…" if late else "追いつけず負け…"
    if match.overtime:
        return "延長の末" + result
    return ("守りきって" if won and facts["led"] else "この試合は") + result


class MatchOverlay:
    """1試合分の演出。時刻を渡すと、そのコマに重ねる。"""

    def __init__(
        self,
        assets: DecorationAssets,
        match: MatchReading,
        captions: Sequence[Caption],
        mouths: Sequence[Mouth],
        key: str,
        extras: Extras = Extras(),
    ) -> None:
        self.assets = assets
        self.match = match
        self.captions = captions
        self.us, self.them = tidy(match.us), tidy(match.them)
        plan, ink = ClimaxPlan(match), InkArt(assets)
        self.ink = ink
        self.character = Character(assets, match, mouths, plan, ink)
        dreams = plan_dreams(match) if extras.dreams else ()
        self.knockout = KnockoutScene(self.character, dreams)
        self.dreams = (
            DreamPainter(extras.dreams, dreams) if extras.dreams else None
        )
        self.standing = (
            StandingPainter(extras.standing, assets, self.us, self.them)
            if extras.standing
            else None
        )
        self.photos = (
            PhotoPainter(extras.photos, match.finish, self._photo_tag)
            if extras.photos
            else None
        )
        self.climax = ClimaxPanel(
            assets,
            match,
            plan,
            ink,
            (self.us, self.them),
            _GRAPH[2:],
            self._lines,
            lambda t, w: self._graph_head(*status(match, t), w),
        )
        # 文字に敷く形は試合ごとに替わる
        self.shape = sum(map(int, re.findall(r"\d", key))) % len(SHAPES)
        self.opening = (
            OpeningPainter(*extras.opening, self.character, ink, self.shape)
            if extras.opening
            else None
        )
        self.lineup = (
            LineupPainter(extras.lineup, assets) if extras.lineup else None
        )
        self.lamps = (
            LampBurstPainter(assets, match, extras.lamps)
            if extras.lamps
            else None
        )
        self.drinks = (
            DrinkPainter(
                match,
                extras.drinks,
                self.character,
                self.knockout,
                self._talking,
                self._shout,
            )
            if extras.drinks
            else None
        )
        self.special = (
            SpecialPainter(
                match, extras.special, extras.special_name, self.character
            )
            if extras.special
            else None
        )
        if self.special:
            self.character.special_pose = self.special.pose
        self.spawn: SpawnPainter | None = None
        self.result: ResultPainter | None = None
        if extras.scenes:
            plans = extras.scenes
            spawn, result = plans.spawn, plans.result
            stage = Stage(
                assets,
                match,
                plans.story,
                self.character,
                ink,
                self.shape,
                result.folder if result else None,
                result.rival if result else None,
            )
            self.spawn = SpawnPainter(stage, spawn) if spawn else None
            if result:
                self.result = ResultPainter(stage, result, plans.source)
        self._titles: dict[tuple[tuple[Row, ...], int], Image] = {}
        self._heads: dict[tuple[str, str, int], Image] = {}
        self._drawn: tuple[tuple[object, ...], Image] | None = None
        self._plain: tuple[tuple[Image, Image], Image] | None = None
        self._cel_boxes: dict[bool, tuple[int, int, int, int, int]] = {}

    def close(self) -> None:
        if self.opening:
            self.opening.close()
        if self.lineup:
            self.lineup.close()
        if self.dreams:
            self.dreams.close()

    def paint(self, im: Image, t: float) -> None:
        gauge = im[:_GAUGE_BAND].copy() if self.special else None
        # 冒頭の予告の間は、予告が縮んだ後ろに並びを見せる
        behind = self.opening is not None and t < self.opening.plan.end
        if self.lineup and behind:
            self.lineup.paint(im, t)
        if self.opening:
            self.opening.paint(im, t)
        if self.lamps:
            self.lamps.paint(im, t)
        if self.drinks:
            self.drinks.before(im, t)
        self._base(im, t)
        if self.drinks:
            self.drinks.after(im, t)
        if self.special and gauge is not None:
            self.special.paint(im, gauge, t)
        if self.spawn:
            self.spawn.paint(im, t)
        if self.standing:
            self.standing.paint(im, t)
        if self.dreams:
            self.dreams.paint(im, t)
        if self.photos:
            self.photos.paint(im, t)
        if self.result:
            self.result.paint(im, t)
        if self.lineup and not behind:
            self.lineup.paint(im, t)

    def _base(self, im: Image, t: float) -> None:
        m = self.match
        if m.finish and t >= m.finish.t:
            self._result(im, t, m.finish)
            return
        self.character.draw(im, t, self.knockout.slide(t))
        self.knockout.draw(im, t, self.us)
        if m.zero - 0.5 <= t <= m.play[1]:
            self._graph(im, t)
        self._caption(im, t)
        if self.climax.closing_soon(t):
            self._closing(im, t)

    def _title(self, rows: tuple[Row, ...], tall: int) -> Image:
        """1行の高さがおよそ tall になる大きさの見出し。"""
        if (rows, tall) not in self._titles:
            s = headline(
                rows, self.us, self.them, self.shape, self.assets.font
            )
            ys, xs = np.where(s[..., 3] > 8)
            s = s[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
            k = tall / rows[0][1]
            self._titles[rows, tall] = cv2.resize(
                s, None, fx=k, fy=k, interpolation=cv2.INTER_AREA
            ).astype(np.uint8)
        return self._titles[rows, tall]

    def _photo_tag(self, text: str, tall: int, wide: float) -> Image:
        return fit(self._title(((text, 100, "us"),), tall), wide)

    def _caption(self, im: Image, t: float) -> None:
        """実況の字幕。話している間だけ、ソマルの下に出す。"""
        for c in self.captions:
            if not c.start <= t < c.end:
                continue
            if hidden(self.match, t) > 0.6:
                return
            role: Side = "us" if c.cue in _GLAD else "them"
            s = self._title(tuple((r, 100, role) for r in _split(c.text)), 50)
            y = min(self._foot(t) + 12, _GRAPH[1] - 8 - s.shape[0])
            pop(im, fit(s, 600), 24, y, t - c.start, c.end - t)
            return

    def _foot(self, t: float) -> float:
        """ソマルの足元。逆転の瞬間は大きくなって下がる。"""
        k = 1 + self.character.pose(t)[1]
        return 338 * k + 8 + 172 * self.character.surge(t, k)

    def _talking(self, start: float, end: float) -> bool:
        return any(c.start <= end and start < c.end for c in self.captions)

    def _shout(
        self, im: Image, text: str, t: float, age: float, left: float
    ) -> None:
        """実況ではない、ソマルの下の一言。"""
        s = fit(self._title(((text, 100, "us"),), 58), 600)
        pop(im, s, 24, self._foot(t) + 34, age, left)

    def _cel_box(self, won: bool) -> tuple[int, int, int, int, int]:
        """勝敗画面のコマ全体を囲む枠と、基準のコマの見えている高さ。"""
        if won not in self._cel_boxes:
            a, b = _WIN_CELS if won else _LOSE_CELS
            q = [
                np.where(self.assets.character[i][..., 3] > 60)
                for i in range(a, b)
            ]
            ys = q[24][0]
            self._cel_boxes[won] = (
                int(min(x.min() for _, x in q)),
                int(min(y.min() for y, _ in q)),
                int(max(x.max() for _, x in q)) + 1,
                int(max(y.max() for y, _ in q)) + 1,
                int(ys.max() - ys.min()) + 1,
            )
        return self._cel_boxes[won]

    def _result(self, im: Image, t: float, finish: MatchEvent) -> None:
        """勝敗画面。見出し・左向きの大きいソマル・大きい字幕を出す。"""
        m = self.match
        u, won = t - finish.t, finish.kind == "win"
        role: Side = "us" if won else "them"
        x0, y0, x1, y1, tall = self._cel_box(won)
        k = _TALL / tall
        width = round((x1 - x0) * k)
        out = ease((u - 1.95) / 0.2)
        if out < 1:  # 下から顔を出し、暗転の前に引っ込む
            n = (_WIN_CELS if won else _LOSE_CELS)[0] + int(min(u, 2.2) * 24)
            fill = 1 if won else self.character.fill(m.play[1])
            b = self.character.body([(n, 1.0)], fill, u)[y0:y1, x0:x1]
            z = cv2.resize(
                b[:, ::-1],
                (width, round((y1 - y0) * k)),
                interpolation=cv2.INTER_CUBIC,
            ).astype(np.uint8)
            z = sticker(z, 0, 7, 14)
            up = back((u - 0.15) / 0.28) if won else ease((u - 0.15) / 0.4)
            drop = (_TALL + 100) * (1 - min(up, 1) + out)
            over(im, z, 1915 - z.shape[1], 1085 - z.shape[0] + drop)
        if 0.3 <= u < _SHUT:
            s = self._title(((story(m, finish), 100, role),), 140)
            pop(im, fit(s, 1500), 20, 20, u - 0.3, _SHUT - u)
        for c in self.captions:
            end = min(c.end, finish.t + _SHUT)
            if c.cue in RESULT_CUES and c.start <= t < end:
                text = c.text.replace("、", "")
                s = fit(self._title(((text, 100, role),), 100), 1900 - width)
                pop(im, s, 24, 1064 - s.shape[0], t - c.start, end - t)

    def _graph_head(self, word: str, number: str, w: int) -> Image:
        """グラフの見出しの帯。自チームの色で塗る。"""
        if (word, number, w) not in self._heads:
            im = PILImage.new("RGBA", (w, HEAD), (*self.us[::-1], 255))
            d = ImageDraw.Draw(im)
            x = 18.0
            for text, n in (
                (word, 38),
                (number, 62 if len(number) <= 3 else 46),
            ):
                if text:
                    font = self.assets.font(n)
                    d.text(
                        (x, HEAD / 2),
                        text,
                        font=font,
                        fill="white",
                        anchor="lm",
                        stroke_width=4,
                        stroke_fill=(18, 18, 22),
                    )
                    x += font.getlength(text) + 12
            self._heads[word, number, w] = np.asarray(im)[
                ..., [2, 1, 0, 3]
            ].copy()
        return self._heads[word, number, w]

    def _graph(self, im: Image, t: float) -> None:
        """左下のグラフと山場のパネル。デス・マップ中は引っこむ。"""
        m = self.match
        if self.climax.closing_soon(t):
            return
        show = (1 - hidden(m, t)) * ease((t - m.zero) / 0.3)
        show *= ease((m.play[1] - t) / 0.2)
        if show <= 0:
            return
        x, y = _GRAPH[:2]
        s = self.climax.draw(t)
        if s is None:
            s = self._usual_panel(t)
        else:
            h, w = s.shape[:2]
            s[..., 3] = _rounded(w, h)
            # 床と同じ色でも帯が溶けないよう、ソマルと同じ黒い縁を付ける
            s = sticker(s, 0, 6, 8)
        self._panel_splash(im, t)
        at = round(x - (x + s.shape[1] - 22) * (1 - show)) - 22
        over(im, s, at, y - 22)

    def _usual_panel(self, t: float) -> Image:
        """いつものグラフ。線が1画素進むか見出しが変わるまで、同じ絵を使う。"""
        parts = self.climax.parts(t)
        if self._plain is None or any(
            a is not b for a, b in zip(self._plain[0], parts, strict=True)
        ):
            s = self.climax.plain(t)
            h, w = s.shape[:2]
            s[..., 3] = _rounded(w, h)
            self._plain = parts, sticker(s, 0, 6, 8)
        return self._plain[1]

    def _panel_splash(self, im: Image, t: float) -> None:
        """山場のパネルの後ろから、上と左へ跳ね上がる飛沫。"""
        if found := self.climax.splash_at(t):
            age, power, color = found
            at = (250, _GRAPH[1] + 60)
            self.ink.splash(im, age, at, 0.62 * power, color, 0.95)

    def _closing(self, im: Image, t: float) -> None:
        """延長の決着。時計やデスの表示に関係なく、勝敗画面の手前まで出す。"""
        if self.climax.splash_at(t) is None and hidden(self.match, t) > 0.5:
            return
        s = self.climax.draw(t)
        if s is None:
            s = self._usual_panel(t)
        else:
            h, w = s.shape[:2]
            s[..., 3] = np.minimum(s[..., 3], _rounded(w, h))
            s = sticker(s, 0, 6, 8)
        self._panel_splash(im, t)
        over(im, s, _GRAPH[0] - 22, _GRAPH[1] - 22)

    def _lines(self, t: float, w: int, h: int) -> Image:
        """両チームの「のこりカウント」の線グラフ。横は試合全体の長さ。"""
        m = self.match
        now = clamp(t, m.zero, self._graph_end)
        low, turns, x = graph_floor(m, t), self._turns(now), self._at_x(now, w)
        # 今の位置は画素に丸めて使うので、丸めた値が同じなら絵も同じ
        key = (
            (w, h, low, round(x), float(np.float32(x).round())),
            [
                sum(m.zero < step.t <= now for step in m.steps(side))
                for side in ("us", "them")
            ],
            turns,
        )
        if self._drawn is None or self._drawn[0] != key:
            self._drawn = key, self._draw_lines(now, low, turns, w, h)
        return self._drawn[1]

    @property
    def _graph_end(self) -> float:
        return max(self.match.play[1], self.match.over)

    def _at_x(self, t: float, w: int) -> float:
        """時刻の横位置。4倍で描くときの画素。"""
        zero, q = self.match.zero, 4 * w / 400
        left, right = max(1, round(42 * q)), max(1, round(12 * q))
        f = clamp((t - zero) / (self._graph_end - zero))
        return left + (w * 4 - left - right) * f

    def _draw_lines(
        self,
        now: float,
        low: float,
        turns: list[tuple[float, int]],
        w: int,
        h: int,
    ) -> Image:
        m = self.match
        q = 4 * w / 400  # 幅400を基準に、4倍で描いて縮める

        def px(v: float) -> int:
            return max(1, round(v * q))

        wide, high = w * 4, h * 4
        left, right, top, bottom = px(42), px(12), px(13), px(13)

        def at_x(a: float) -> float:
            return self._at_x(a, w)

        def at_y(v: float) -> float:
            return top + (high - top - bottom) * (100 - v) / (100 - low)

        im = np.zeros((high, wide, 3), np.uint8) + np.array(DARK, np.uint8)
        for i, (a, side) in enumerate(turns):  # リード側の色を薄く敷く
            b = turns[i + 1][0] if i + 1 < len(turns) else now
            if side:
                c = np.array(self.us if side > 0 else self.them, np.float32)
                c = c * 0.34 + np.array(DARK, np.float32) * 0.66
                area = im[top : high - bottom, round(at_x(a)) : round(at_x(b))]
                area[:] = c.astype(np.uint8)
        if not m.has_count:  # 線も目盛りも描かない
            x = round(at_x(now))
            cv2.line(im, (x, top), (x, high - bottom), (235, 235, 235), px(2))
            return self._shrink(im, w, h)
        marks = [v for v in (100, 50, 0) if at_y(v) <= high - bottom + 1]
        for v in marks:
            y = round(at_y(v))
            cv2.line(
                im, (left, y), (wide - right, y), (150, 146, 146), px(0.8)
            )
        canvas = PILImage.fromarray(im)
        d = ImageDraw.Draw(canvas)
        for v in marks:
            d.text(
                (left - px(6), at_y(v)),
                str(v),
                font=self.assets.font(px(13)),
                fill=(185, 181, 181),
                anchor="rm",
            )
        im = np.array(canvas)
        # 自チームを太く。重なっても見えるよう、細い相手の線を上に描く
        sides: tuple[tuple[Side, Color, float], ...] = (
            ("us", self.us, 8),
            ("them", self.them, 2.4),
        )
        for side, color, thick in sides:
            pts, v = [(at_x(m.zero), at_y(100))], 100
            for step in m.steps(side):
                if m.zero < step.t <= now:
                    x = at_x(step.t)
                    pts += [(x, at_y(v)), (x, at_y(step.value))]
                    v = step.value
            pts.append((at_x(now), at_y(v)))
            line = np.array(pts, np.float32).round().astype(np.int32)
            tip = (int(line[-1][0]), int(line[-1][1]))
            for c, grow, dot in (((255, 255, 255), 3.4, 3.7), (color, 0, 2)):
                cv2.polylines(
                    im, [line], False, c, px(thick + grow), cv2.LINE_AA
                )
                cv2.circle(im, tip, px(thick / 2 + dot), c, -1, cv2.LINE_AA)
        return self._shrink(im, w, h)

    def _turns(self, now: float) -> list[tuple[float, int]]:
        m = self.match
        if not m.has_count:
            return [(max(s.t, m.zero), s.value) for s in m.sway if s.t <= now]
        return [
            (e.t, 1 if e.kind == "lead" else -1)
            for e in m.swings
            if e.kind in ("lead", "lost") and e.t <= now
        ]

    @staticmethod
    def _shrink(im: Image, w: int, h: int) -> Image:
        small = cv2.resize(im, (w, h), interpolation=cv2.INTER_AREA)
        return np.dstack([small, _rounded(w, h)]).astype(np.uint8)
