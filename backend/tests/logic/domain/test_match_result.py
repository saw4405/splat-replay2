"""リザルトの型とサムネイルの案は、確かめられる事実だけで選ぶ。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from splat_replay.domain.models.match_reading import (
    CountStep,
    MatchEvent,
    MatchReading,
    Wipeout,
)
from splat_replay.domain.models.match_story import (
    MatchRecord,
    MatchStory,
    Medal,
    OwnFall,
    OwnKill,
    Tally,
)
from splat_replay.domain.services.match_result import (
    best_of,
    choose_pattern,
    find_rival,
    fitting_patterns,
    highlight_panels,
)
from splat_replay.domain.services.session_thumbnail import (
    Session,
    SessionMatch,
    choose_design,
    rate_designs,
)

STORY = MatchStory(
    own_slot=1,
    us=("ホクサイ", "スパッタリー・ヒュー", None, None),
    them=("わかばシューター", "スプラローラー", "N-ZAP85", "ホクサイ"),
    kills=(OwnKill(50.0, 1), OwnKill(80.0, 1), OwnKill(90.0, 2)),
    falls=(OwnFall(60.0, 65.0, "スプラローラー", True),),
    tally=Tally(5, 1, 2),
    day=(12, 16),
    points=1200,
)


def _match(**change: object) -> MatchReading:
    match = MatchReading(
        rule="area",
        duration=330.0,
        zero=10.0,
        total=300,
        us=(0, 200, 255),
        them=(255, 60, 60),
        count_us=(CountStep(0.0, 100),),
        count_them=(CountStep(0.0, 100),),
        penalty_us=(CountStep(0.0, 0),),
        sway=(),
        raw_events=(MatchEvent(315.0, "win"),),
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
    )
    return replace(match, **change)  # type: ignore[arg-type]


def test_rival_is_told_only_when_every_opponent_is_identified() -> None:
    rival = find_rival(STORY)

    assert rival and (rival.weapon, rival.won, rival.lost) == (
        "スプラローラー",
        2,
        1,
    )
    # 同じブキの別人にやられたかもしれない試合では、相手を決めない
    unknown = replace(STORY, them=(None, *STORY.them[1:]))
    twins = replace(STORY, them=("スプラローラー", *STORY.them[1:]))
    assert find_rival(unknown) is None
    assert find_rival(twins) is None


def test_records_need_enough_matches_to_compare() -> None:
    past = [Tally(4, 0, 2)] * 8

    assert best_of(STORY, 300.0, past[:7]) is None
    best = best_of(STORY, 300.0, past)
    assert best and (best.kind, best.value, best.matches) == ("kill", 5, 9)
    # 早く終わった試合で「やられた数が最少」とは言わない
    few = replace(STORY, tally=Tally(0, 0, 0))
    often = [Tally(4, 3, 2)] * 8
    assert best_of(few, 200.0, often) is None
    assert best_of(few, 300.0, often) is not None


def test_patterns_follow_what_was_read() -> None:
    match = _match()

    assert fitting_patterns(match, STORY, [], []) == ["duel", "card", "want"]
    # 塗りポイントが読めなければ、懸賞金の額を作らない
    blank = replace(STORY, points=None, them=(None,) * 4)
    assert fitting_patterns(match, blank, [], []) == ["card"]
    shark = replace(STORY, medals=(Medal("サメライド No.1", True),))
    lost = _match(raw_events=(MatchEvent(315.0, "lose"),))
    assert "jaws" in fitting_patterns(match, shark, [], [])
    assert "jaws" not in fitting_patterns(lost, shark, [], [])
    records = [MatchRecord(str(i), None, 1000 + i, 50.0) for i in range(5)]
    assert "huge" in fitting_patterns(match, STORY, [], records)


def test_least_recently_used_pattern_is_chosen() -> None:
    fits = ["hi", "duel", "card", "want"]

    assert choose_pattern(fits, []) == "hi"  # type: ignore[arg-type]
    used = ["want", "hi", None, "duel"]
    assert choose_pattern(fits, used) == "card"  # type: ignore[arg-type]
    assert choose_pattern([], used) is None


def test_single_highlight_is_split_into_moments() -> None:
    match = _match(
        multi_kills=((100.0, 100.1, 103.0),),
        wipeouts=(Wipeout(104.0, 4, None),),
    )

    panels = highlight_panels(match)

    assert [p.text for p in panels] == [
        "2人まとめて！",
        "3人目！",
        "相手が全滅！",
    ]
    assert [p.main for p in panels] == [False, False, True]


def _session(results: str, gap: int | None = None) -> Session:
    return Session(
        tuple(
            SessionMatch(
                {"o": True, "x": False}.get(r), 10, None, follows_gap=i == gap
            )
            for i, r in enumerate(results)
        )
    )


@pytest.mark.parametrize(
    ("session", "expected", "missing"),
    [
        (_session("xxooo"), {"broken": 3, "gift": 2, "crowd": 1}, "board"),
        # 間に結果の分からない試合があれば、連勝も勝敗の数も言わない
        (_session("xxooo", gap=3), {"eye": 1}, "gift broken crayon crowd"),
        (_session("ooo?"), {"gift": 2}, "crayon board crowd faces"),
    ],
)
def test_thumbnail_claims_need_complete_results(
    session: Session, expected: dict[str, int], missing: str
) -> None:
    rated = rate_designs(session, scenes=1, heroes=1)

    assert expected.items() <= rated.items()
    assert not set(missing.split()) & set(rated)


def test_thumbnail_design_changes_from_video_to_video() -> None:
    rated = rate_designs(_session("oxo"), scenes=1, heroes=0)

    first = choose_design(rated, [])
    assert first == "eye"
    assert choose_design(rated, [first]) == "glass"
    assert choose_design(rated, [first], skip={"glass"}) == "crayon"
    assert choose_design(rated, [], skip=set(rated)) is None
