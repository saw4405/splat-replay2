"""見せ場の選び方。予告で結末を匂わせず、山場は読めた事実だけで決める。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from splat_replay.domain.models.match_reading import (
    CountStep,
    MatchEvent,
    MatchReading,
    SquadState,
)
from splat_replay.domain.services.match_climax import ClimaxPlan, wipeouts
from splat_replay.domain.services.match_opening import pick_scene, title_rows

SECONDS = 3.0


def _match() -> MatchReading:
    """相手がリードし、残り40秒で追い上げる試合。時計は10〜310秒。"""
    return MatchReading(
        rule="area",
        duration=330.0,
        zero=10.0,
        total=300,
        us=(0, 200, 255),
        them=(255, 60, 60),
        count_us=(
            CountStep(0.0, 100),
            CountStep(150.0, 70),
            CountStep(270.0, 60),
        ),
        count_them=(CountStep(0.0, 100), CountStep(100.0, 45)),
        penalty_us=(CountStep(0.0, 0),),
        sway=(),
        raw_events=(MatchEvent(100.0, "lost"), MatchEvent(315.0, "lose")),
        badge=(),
        hide=(),
        clock_spans=((10.0, 309.0),),
        overtime_spans=(),
        dead_labels=(),
        alive_labels=(),
        squad=(),
        notices=(),
        specials=(),
        deaths=(),
        knockout=False,
        multi_kills=(),
        wiped=(),
        while_dead=(),
        raw_squad=(SquadState(10.0, "1111", "1111"),),
    )


def test_opening_shows_a_close_chase_with_numbers_on_screen() -> None:
    match = _match()

    scene = pick_scene(match, SECONDS)

    assert scene is not None
    assert (scene.kind, scene.t) == ("last", pytest.approx(269.2))
    rows = [text for text, _, _ in title_rows(match, scene, 271.0)]
    assert rows == ["このあと 残り40秒", "逆転まで16", "間に合う？"]
    # 画面の時計は切り上げで減るので、1分をまたいでも1秒ずつ減る
    clocks = [title_rows(match, scene, t)[0][0] for t in (188.5, 249.5, 250.5)]
    assert clocks == [
        "このあと 残り2分02秒",
        "このあと 残り1分01秒",
        "このあと 残り1分00秒",
    ]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (
            {"raw_squad": (SquadState(10.0, "xx11", "1111"),)},
            "人数が偏っている",
        ),
        ({"raw_squad": ()}, "残り1分から人数を読めない"),
        (
            {
                "count_us": (CountStep(0.0, 100), CountStep(270.0, 50)),
            },
            "逆転まであとわずか",
        ),
        (
            {
                "raw_events": (
                    MatchEvent(100.0, "lost"),
                    MatchEvent(278.0, "lose"),
                )
            },
            "決着の直前",
        ),
        (
            {
                "raw_events": (
                    MatchEvent(100.0, "lost"),
                    MatchEvent(271.0, "lead"),
                    MatchEvent(315.0, "win"),
                )
            },
            "途中で逆転する",
        ),
        ({"hide": ((270.0, 275.0),)}, "画面が隠れる"),
    ],
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_opening_never_uses_a_scene_that_hints_the_result(
    change: dict[str, object], reason: str
) -> None:
    scene = pick_scene(replace(_match(), **change), SECONDS)

    # ほかの場面を選ぶのはよい
    assert scene is None or scene.t != pytest.approx(269.2), reason


def test_opening_is_omitted_when_the_result_was_not_read() -> None:
    match = replace(_match(), raw_events=(MatchEvent(100.0, "lost"),))

    assert pick_scene(match, SECONDS) is None


def test_overtime_comeback_without_a_lead_tag_is_the_closing_climax() -> None:
    lost, win = MatchEvent(100.0, "lost"), MatchEvent(325.0, "win")
    overtime = ((309.0, 320.0),)
    match = replace(_match(), raw_events=(lost, win), overtime_spans=overtime)

    closing = ClimaxPlan(match).closing

    assert closing is not None
    assert closing.t == pytest.approx(320.2)
    lose = replace(match, raw_events=(lost, MatchEvent(325.0, "lose")))
    regular = replace(match, overtime_spans=())
    assert ClimaxPlan(lose).closing is None
    assert ClimaxPlan(regular).closing is None


def test_wipeout_tells_seconds_only_when_the_order_was_read() -> None:
    falling = [
        SquadState(50.0, "1111", "1111"),
        SquadState(52.0, "1x11", "x111"),
        SquadState(53.0, "1x11", "xx1x"),
        SquadState(54.5, "1x11", "xxxx"),
    ]
    revived = [SquadState(51.0, "1111", "xxxx"), *falling[1:]]

    (known,) = wipeouts([54.5], falling)
    (unclear,) = wipeouts([54.5], revived)
    (unread,) = wipeouts([54.5], [])

    assert (known.allies, known.seconds) == (3, 2.5)
    assert (unclear.allies, unclear.seconds) == (3, None)
    assert (unread.allies, unread.seconds) == (None, None)
    match = replace(_match(), wipeouts=(known, replace(unclear, t=80.0)))
    rows = [c.rows for c in ClimaxPlan(match).climaxes if c.kind == "wipe"]
    assert rows == [("3秒で", "全員撃破！"), ("相手を", "全員撃破！")]
