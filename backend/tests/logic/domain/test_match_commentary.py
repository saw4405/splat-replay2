"""実況の句を置く規則。読めないことは言わず、画面を離れている間は話さない。"""

from __future__ import annotations

from dataclasses import replace

from splat_replay.domain.models.match_reading import (
    CountStep,
    MatchEvent,
    MatchReading,
    OwnDeath,
)
from splat_replay.domain.services.match_commentary import (
    GAP,
    SpokenLine,
    VoiceLine,
    plan_commentary,
)

LULLS = ("none", "close", "ahead", "behind")


def _match() -> MatchReading:
    """40秒に先制し、100〜108秒に倒れ、300秒に勝つ試合。"""
    return MatchReading(
        rule="area",
        duration=305.0,
        zero=10.0,
        total=300,
        us=(0, 200, 255),
        them=(255, 60, 60),
        count_us=(CountStep(0.0, 100), CountStep(40.0, 90)),
        count_them=(CountStep(0.0, 100),),
        penalty_us=(CountStep(0.0, 0),),
        sway=(),
        raw_events=(
            MatchEvent(40.0, "lead"),
            MatchEvent(60.0, "kill"),
            MatchEvent(300.0, "win"),
        ),
        badge=(),
        hide=((100.0, 108.0),),
        clock_spans=((10.0, 299.0),),
        overtime_spans=(),
        dead_labels=((100.0, 107.0),),
        alive_labels=((108.0, 120.0),),
        squad=(),
        notices=(),
        specials=(),
        deaths=(OwnDeath(100.0, 107.0),),
        knockout=False,
        multi_kills=(),
        wiped=(),
        while_dead=(),
    )


def _bank() -> list[VoiceLine]:
    cues = ["start", "first_lead", "kill", "win", "back", "adv"]
    cues += [f"lull_{name}" for name in LULLS]
    return [
        VoiceLine(f"{cue}_{i}", cue, f"{cue}{i}", 1.5)
        for cue in cues
        for i in range(4)
    ]


def _cues(lines: list[SpokenLine]) -> set[str]:
    return {p.cue for p in lines}


def test_lines_follow_events_without_overlap_or_speaking_while_away() -> None:
    match = _match()

    lines = plan_commentary(match, _bank(), "20261216_213446")

    assert {"start", "first_lead", "kill", "win"} <= _cues(lines)
    assert all(a.end + GAP <= b.t + 1e-9 for a, b in zip(lines, lines[1:]))
    assert not any(100.0 <= p.t <= 108.0 for p in lines)
    assert next(p.t for p in lines if p.cue == "first_lead") > 40.0


def test_unreadable_values_do_not_satisfy_conditions() -> None:
    # 編成を読めない試合（squad が空）では、人数の句も条件つきの句も言わない
    bank = [
        *_bank(),
        VoiceLine(
            "kill_few", "kill", "人数", 1.5, conditions=({"us": (4, 4)},)
        ),
    ]

    names = {
        p.line.name
        for seed in range(12)
        for p in plan_commentary(_match(), bank, f"試合{seed}")
    }

    assert "kill_few" not in names
    assert not any(name.startswith("adv") for name in names)


def test_same_match_repeats_and_recent_lines_are_avoided() -> None:
    match, bank = _match(), _bank()

    first = plan_commentary(match, bank, "a")
    used = [p.line.name for p in first]
    again = plan_commentary(match, bank, "a")
    after = plan_commentary(match, bank, "a", used)

    def opening(lines: list[SpokenLine]) -> str:
        return next(p.line.name for p in lines if p.cue == "start")

    assert again == first
    assert opening(after) != opening(first)


def test_recording_cut_before_the_result_is_planned_within_its_length() -> (
    None
):
    whole = _match()
    match = replace(
        whole,
        duration=80.0,
        raw_events=whole.raw_events[:2],
        clock_spans=((10.0, 79.0),),
    )

    lines = plan_commentary(match, _bank(), "a")

    assert lines and lines[-1].t < 80.0


def test_lines_limited_to_other_rules_are_not_used() -> None:
    bank = [
        replace(v, rules=frozenset({"yagura"})) if v.cue == "kill" else v
        for v in _bank()
    ]

    assert "kill" not in _cues(plan_commentary(_match(), bank, "a"))
