"""冒頭の予告に使う場面・問い・句を決める規則。

結末が読める場面は選ばない。勝敗は、文言にも選ぶ条件にも使わない。
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Literal

from splat_replay.domain.models.match_reading import MatchReading, Side
from splat_replay.domain.services.match_commentary import VoiceLine

SceneKind = Literal[
    "last", "hold", "ko", "behind", "ahead", "even", "wipe", "wiped", "nuri"
]
RowRole = Literal["us", "key", "two"]
TitleRow = tuple[str, int, RowRole]  # 文字, 大きさ, 役割
_Found = tuple[int, float, Side]  # カウント差, 時刻, 側

EAT = 0.62  # 映像が玉に縮みはじめてから、食べ終わるまで
SPEAK_AT = 0.35  # 句を話し始める時刻
_CLEAR = 8.0  # 予告は、決着のこの秒数より前に終わる
_MARGIN = 8  # 逆転と決着まで、これだけカウントが残る間だけ映す
_LOPSIDED = 2  # 生きている人数の差がこれ以上なら、次が読めるので映さない
_CLOSE = 30  # 接戦とみなすカウント差
_TAKE = ("うばった", "確保した", "こわした")
_TAKEN = ("うばわれた", "確保された", "こわされた")
# どの場面でも言える句だけを使う
_LINES: dict[SceneKind, tuple[str, ...]] = {
    "last": ("lull_close_0", "lull_close_4", "lull_close_1"),
    "hold": ("lull_close_4", "lull_close_0", "lull_close_1"),
    "ko": ("lull_close_1", "lull_close_4"),
    "wipe": ("lull_close_1", "lull_close_0"),
    "wiped": ("lull_behind_4", "lull_close_1"),
    "behind": ("lull_behind_4", "lull_close_1", "lull_close_0"),
    "ahead": ("lull_close_2", "lull_close_1", "lull_close_4"),
    "even": ("lull_close_0", "lull_close_2"),
    "nuri": ("lull_close_0", "lull_close_2"),
}
_SHORT_LINE = "lull_close_1"


@dataclass(frozen=True)
class OpeningScene:
    kind: SceneKind
    t: float  # 予告で見せ始める、録画の秒
    seconds: float  # 予告の長さ
    sign: int = 0  # ナワバリで優勢な側
    weak: bool = False  # 引きの強い場面が無く、中盤の接戦で代えた


def opening_seconds(card_end: float | None) -> float:
    """予告の長さ。ルール名が読める時間を残し、文字を読む時間も取る。"""
    end = 4.0 if card_end is None else card_end
    return min(3.6, max(2.4, end - 1.5))


def pick_scene(match: MatchReading, seconds: float) -> OpeningScene | None:
    """予告に使う場面。結末を読ませずに見せられる場面が無ければ None。"""
    if match.finish is None:
        return None
    return _Picker(match, seconds, match.finish.t).pick()


def choose_line(
    scene: OpeningScene,
    voices: Sequence[VoiceLine],
    used: Collection[str],
    past: Sequence[str],
) -> VoiceLine | None:
    """本編で言う句を避け、しばらく言っていない順に選ぶ。"""
    lines = {v.name: v for v in voices}
    names = [n for n in _LINES[scene.kind] if n not in used]
    names = names or list(_LINES[scene.kind])
    if scene.weak:
        names = [_SHORT_LINE]
    last = {name: i for i, name in enumerate(past)}
    names.sort(key=lambda n: last.get(n, -1))
    limit = scene.seconds + EAT - 0.43 - SPEAK_AT
    for name in names:
        if name in lines and lines[name].seconds <= limit:
            return lines[name]
    return lines.get(_SHORT_LINE)


def title_rows(
    match: MatchReading, scene: OpeningScene, t: float
) -> tuple[TitleRow, ...]:
    """録画の t 秒での見出し3行。数字は試合の進みに合わせて変わる。"""
    kind, soon = scene.kind, "このあと "
    clock = soon + _clock(match, t)
    need = f"逆転まで{match.need(t) or 1}"
    lead = f"リード+{abs(match.diff(t) or 0)}"
    ahead = match.sign(t) > 0
    top, middle, question = {
        "last": (clock, need, "間に合う？"),
        "hold": (clock, lead, "守りきれる？"),
        "ko": (
            soon,
            f"ノックアウトまで{match.count('us', t)}",
            "決めきれる？",
        ),
        "behind": (clock, need, "追いつける？"),
        "ahead": (clock, lead, "守りきれる？"),
        "wipe": (
            soon,
            "相手が全滅！",
            "突き放せる？" if ahead else "逆転できる？",
        ),
        "wiped": (
            soon,
            "味方が全滅…",
            "守りきれる？" if ahead else "立て直せる？",
        ),
        "even": (clock, "まだ互角", "どっちが勝つ？"),
        "nuri": (
            clock,
            ("まだ互角", "いま優勢", "いまピンチ")[scene.sign],
            ("どっちが勝つ？", "守りきれる？", "塗り返せる？")[scene.sign],
        ),
    }[kind]

    def size(text: str, largest: int) -> int:
        return min(largest, int(1180 / len(text)))

    return (
        (top, size(top, 104), "key"),
        (middle, size(middle, 150), "us"),
        (question, size(question, 226), "two"),
    )


def _clock(match: MatchReading, t: float) -> str:
    # 画面の時計が替わるコマに合わせる
    left = match.over - t + 0.07
    if left <= 0:
        return "延長！"
    seconds = int(left) + 1
    if seconds < 60:
        return f"残り{seconds}秒"
    return f"残り{seconds // 60}分{seconds % 60:02d}秒"


def _best(found: Iterable[_Found]) -> _Found:
    """差が小さい順、同じなら後の場面。"""

    def order(scene: _Found) -> tuple[int, float]:
        return scene[0], -scene[1]

    return min(found, key=order)


class _Picker:
    def __init__(
        self, match: MatchReading, seconds: float, finish: float
    ) -> None:
        self.m = match
        self.n = seconds
        self.finish = finish

    def pick(self) -> OpeningScene | None:
        m = self.m
        last_minute, middle = m.over - 60, m.zero + 45
        if not m.has_count:
            for t in range(int(last_minute), int(m.over - 10)):
                if self._safe(t):
                    return self._scene("nuri", t, sign=m.sign(t))
            return None
        # 残り1分と延長で、追う側が迫った
        if found := self._chases(last_minute):
            _, t, side = _best(found)
            return self._scene("last" if side == "us" else "hold", t)
        if found := self._wipes(middle, last_minute):
            _, t, side = _best(found)
            return self._scene("wipe" if side == "them" else "wiped", t)
        if (at := self._near_knockout()) is not None:
            return self._scene("ko", at)
        if found := self._chases(middle):
            _, t, side = _best(found)
            return self._scene("behind" if side == "us" else "ahead", t)
        for since, weak in ((max(last_minute, middle), False), (middle, True)):
            if close := self._close(since):
                _, t, _ = _best(close)
                kinds: tuple[SceneKind, ...] = ("even", "ahead", "behind")
                return self._scene(kinds[m.sign(t)], t, weak=weak)
        return None

    def _scene(
        self, kind: SceneKind, t: float, *, sign: int = 0, weak: bool = False
    ) -> OpeningScene:
        return OpeningScene(kind, float(t), self.n, sign, weak)

    def _alive(self, t: float) -> tuple[int, int] | None:
        """(自チーム, 相手)の人数。読めない間は2秒前までさかのぼる。"""
        for back in (0, 0.5, 1, 1.5, 2):
            state = next(
                (s for s in reversed(self.m.raw_squad) if s.t <= t - back),
                None,
            )
            if state and state.us and state.them:
                return 4 - state.us.count("x"), 4 - state.them.count("x")
        return None

    def _open(self, t: float, any_squad: bool) -> bool:
        """t の画面から、この先が読めない。"""
        m = self.m
        if not any_squad:
            alive = self._alive(t)
            if alive is None:
                if m.over - t < 60:
                    return False
            elif abs(alive[0] - alive[1]) >= _LOPSIDED:
                return False
        if not m.has_count:
            return True
        if min(m.count("us", t), m.count("them", t)) < _MARGIN:
            return False
        d, sign = m.diff(t), m.sign(t)
        if not sign or d is None:
            return True
        return ((m.need(t) or 0) if sign < 0 else d + 1) >= _MARGIN

    def _through(self, t: float) -> list[float]:
        return [t + i / 6 for i in range(int((self.n + 0.3) * 6) + 1)]

    def _safe(self, t: float, any_squad: bool = False) -> bool:
        """予告の映像が、答えを見せも匂わせもしない。"""
        m, end = self.m, t + self.n
        if t < m.zero + 1 or end > self.finish - _CLEAR:
            return False
        if any(a < end and t < b for a, b in m.hide):
            return False
        if any(
            e.kind in ("lead", "lost") and t < e.t <= end for e in m.swings
        ):
            return False
        return all(self._open(a, any_squad) for a in self._through(t))

    @cached_property
    def _moves(self) -> list[tuple[float, Side]]:
        """カウントが進んだ・通知が出た瞬間の少し手前と、その側。"""
        sides: tuple[tuple[Side, tuple[str, ...]], ...] = (
            ("us", _TAKE),
            ("them", _TAKEN),
        )
        out: list[tuple[float, Side]] = []
        for side, words in sides:
            for step in self.m.steps(side)[1:]:
                out.append((step.t - 0.8, side))
            for q in self.m.notices:
                if any(w in q.text for w in words):
                    out.append((q.t - 1.1, side))
        return sorted(out)

    def _chases(self, since: float) -> list[_Found]:
        """追う側がカウントを進めている接戦。(差, 時刻, 追う側)。"""
        m = self.m
        out: list[_Found] = []
        for t, side in self._moves:
            sign, d = m.sign(t), m.diff(t)
            chaser: Side = "us" if sign < 0 else "them"
            if t < since or d is None or not sign or chaser != side:
                continue
            gap = (m.need(t) or 0) if sign < 0 else d
            if 1 <= gap <= _CLOSE and self._safe(t):
                out.append((gap, t, side))
        return out

    def _wipes(self, since: float, until: float) -> list[_Found]:
        """どちらかの全滅で、接戦の場面。(差, 時刻, 全滅した側)。"""
        m = self.m
        out: list[_Found] = []
        for state in m.squad:
            t = state.t + 0.3
            d = m.diff(t)
            sides: tuple[tuple[Side, str | None], ...] = (
                ("us", state.us),
                ("them", state.them),
            )
            for side, letters in sides:
                if (
                    letters == "xxxx"
                    and since < state.t < until
                    and d is not None
                    and abs(d) <= _CLOSE
                    and m.sign(t)
                    and self._safe(t, any_squad=True)
                ):
                    out.append((abs(d), t, side))
        return out

    def _near_knockout(self) -> float | None:
        """自チームがノックアウトの手前まで進み、すぐには決まらなかった。"""
        reached = next(
            (s.t for s in self.m.count_us if 0 < s.value <= _MARGIN + 7),
            None,
        )
        if not reached:
            return None
        for before in (0.4, -0.6, -1.6):
            t = reached - self.n + before
            if self._safe(t) and all(
                abs(self.m.diff(a) or 0) <= _CLOSE for a in self._through(t)
            ):
                return t
        return None

    def _close(self, since: float) -> list[_Found]:
        """僅差の場面。"""
        m = self.m
        out: list[_Found] = []
        for t in range(int(since), int(self.finish)):
            d = m.diff(t)
            if d is None:
                continue
            gap = (m.need(t) or 0) if m.sign(t) < 0 else abs(d)
            if gap <= _CLOSE and self._safe(t):
                out.append((gap, float(t), "us"))
        return out
