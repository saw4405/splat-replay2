"""倒れている間にソマルが見る夢を、いつ、どこから見せるか。"""

from __future__ import annotations

from dataclasses import dataclass

from ..models.match_reading import MatchReading

_LEAST = 0.8  # これより短い夢は、見ても分からないので出さない
_HIT = 0.12  # やられた瞬間まで含める


@dataclass(frozen=True)
class Dream:
    """やられる直前の映像を、復活の直前まで流す。"""

    fall: float  # やられた時刻
    start: float
    pop: float  # 夢が割れて、目を覚ます時刻
    film: float  # 流す映像の始まり。終わりは、やられた瞬間
    film_end: float

    @property
    def span(self) -> float:
        return self.pop - self.start


def plan_dreams(match: MatchReading) -> tuple[Dream, ...]:
    """長さは、やられてから戻るまでの時間に合わせる。

    ドリンクや復活短縮で早く戻るときは、夢もそのぶん短くなる。
    """
    out: list[Dream] = []
    for fall, back in match.own_knockouts:
        whole = back - fall
        start = fall + min(0.75, 0.2 * whole)
        pop = back - min(0.9, 0.25 * whole)
        span = pop - start
        if span < _LEAST:
            continue
        # 前のデスやマップは見せない。足りない分は、半分の速さまで遅くする
        clear = max((b for _, b in match.hide if b <= fall - 0.5), default=0.0)
        end = fall + _HIT
        length = min(span, max(span / 2, end - clear - 0.3))
        out.append(Dream(fall, start, pop, max(0.0, end - length), end))
    return tuple(out)
