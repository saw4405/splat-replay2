"""読めない演出があっても、ほかの演出は付ける。ドリンクの効果の区切り方。"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from splat_replay.application.interfaces.match_decoration import MatchPast
from splat_replay.domain.models.match_reading import OwnDeath
from splat_replay.domain.models.match_story import Standing
from splat_replay.infrastructure.adapters.decoration.painting.special import (
    SpecialPainter,
)
from splat_replay.infrastructure.adapters.decoration.painting.wings import (
    evolutions,
)
from splat_replay.infrastructure.adapters.decoration.reading.special_gauge import (  # noqa: E501
    SpecialMoment,
    SpecialReading,
)
from splat_replay.infrastructure.adapters.decoration.reading.timeline import (
    own_specials,
)
from splat_replay.infrastructure.adapters.decoration import props, worker
from splat_replay.infrastructure.adapters.decoration.errors import (
    DecorationError,
)
from splat_replay.infrastructure.adapters.decoration.gate import OpenGate
from splat_replay.infrastructure.adapters.decoration.job import (
    Job,
    JobFolder,
)
from splat_replay.infrastructure.adapters.decoration.reading.drinks import (
    DrinkEffect,
    DrinkReading,
    _effects,
    _Mark,
    _own,
)


def test_unreadable_effect_does_not_drop_the_others(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    drinks = DrinkReading((DrinkEffect(20.0, 37.0, "time"),), ())
    monkeypatch.setattr(
        worker,
        "read_lamp_track",
        MagicMock(side_effect=DecorationError("読めません")),
    )
    monkeypatch.setattr(worker, "read_drinks", lambda *_: drinks)
    match = MagicMock(us=(0, 0, 255), them=(255, 0, 0), specials=())
    job = Job(tmp_path, tmp_path, tmp_path, tmp_path, 0, "試合")

    extras, story = worker._read_extras(
        job,
        match,
        MagicMock(side_effect=DecorationError("読めません")),
        MagicMock(),
        tmp_path / "props",
        [],
        MagicMock(),
        MagicMock(),
        OpenGate(),
    )

    assert story is None
    assert extras.scenes is None
    assert extras.lamps is None
    assert extras.opening is None
    assert extras.drinks is drinks


def test_drink_ends_by_death_next_drink_or_standard_time() -> None:
    match = MagicMock(
        deaths=(OwnDeath(30.0, 35.0), OwnDeath(121.5, 126.0)),
        play=(10.0, 300.0),
    )
    glow = [0.5, 1.0, 1.5]
    marks = [
        (_Mark(20.0, 1.2, 960, 300), glow),
        (_Mark(60.0, 1.2, 960, 300), glow),
        (_Mark(70.0, 1.2, 960, 300), glow),
        # 山形が出ないのは、近くで飲んだ味方
        (_Mark(100.0, 1.2, 960, 300), []),
        # すぐやられた回は、山形が足りなくても自分とみなす
        (_Mark(120.0, 1.2, 960, 300), []),
    ]

    effects = _effects(match, _own(match, marks))

    assert effects == (
        DrinkEffect(20.0, 30.0, "death"),
        DrinkEffect(60.0, 70.0, "time"),
        DrinkEffect(70.0, 87.0, "time"),
        DrinkEffect(120.0, 121.5, "death"),
    )


def test_full_gauge_is_not_shown_as_ready_while_defeated() -> None:
    """2026-12-16 21:34 の試合。倒れてもゲージが満タンのまま残っていた。"""
    gauge = [(t / 5, 1.0) for t in range(332, 400)]
    gauge = [(t, v) for t, v in gauge if not 73.0 < t < 74.4]
    gauge += [(t / 5, 0.0) for t in range(400, 420)]

    held = own_specials(gauge, [(70.8, 73.0)], 10.0, 300.0)

    assert [(s.full, s.end, s.how, s.resumed) for s in held] == [
        (66.4, 70.8, "down", False),
        (73.0, 80.0, "use", True),
    ]
    # 復活でゲージが減った試合では、倒れたところで終わる
    emptied = [(t, 1.0 if t <= 73.0 else 0.5) for t, _ in gauge]
    lost = own_specials(emptied, [(70.8, 73.2)], 10.0, 300.0)
    assert [(s.end, s.how) for s in lost] == [(70.8, "death")]


def test_special_banner_does_not_outlive_the_player() -> None:
    """使い終わりを読み違えても、倒れている間に「使用中」を残さない。"""
    match = MagicMock(deaths=(OwnDeath(30.0, 35.0), OwnDeath(84.0, 90.0)))
    moment = SpecialMoment(60.0, 80.0, "use", empty=95.0)
    painter = SpecialPainter(
        match,
        SpecialReading((moment,), MagicMock()),
        "サメライド",
        MagicMock(),
    )

    assert painter.state(83.9)[0] == "use"
    assert painter.state(84.1)[0] == "out"
    assert painter.state(84.6)[0] == "off"


def test_wings_evolve_up_to_three_times_only_while_powered_up() -> None:
    effect = DrinkEffect(20.0, 37.0, "time")

    # 飲む前、変身の途中、効果が切れる直前の撃破では進化しない
    assert evolutions(effect, (19.0, 20.2, 36.8)) == ()
    assert evolutions(effect, (22.0, 25.0, 30.0, 33.0)) == pytest.approx(
        (22.45, 25.45, 30.45)
    )


@pytest.mark.parametrize("total", [4, 5])
def test_rate_is_not_told_from_a_few_matches(total: int) -> None:
    standing = Standing("ステージ", "ルール", total - 1, 1)

    assert standing.percent == (80 if total == 5 else None)


def test_standing_reaches_the_worker(tmp_path: Path) -> None:
    folder = JobFolder(tmp_path)
    past = MatchPast(standing=Standing("ステージ", "ルール", 3, 2))

    folder.write_job(
        Job(tmp_path, tmp_path, tmp_path, tmp_path, 0, "試合", past=past)
    )

    assert folder.read_job().past == past


@pytest.mark.parametrize(
    ("photographed", "kind"), [(True, "card"), (False, "hi")]
)
def test_result_does_not_repeat_the_scenes_shown_as_photos(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    photographed: bool,
    kind: str,
) -> None:
    monkeypatch.setattr(props, "_begin", lambda *_: (1.0, False))
    monkeypatch.setattr(props, "fitting_patterns", lambda *_: ["hi", "card"])
    monkeypatch.setattr(props.ResultPlanner, "_prepare", lambda *_: None)
    monkeypatch.setattr(props.ResultPlanner, "_cut_hero", lambda *_: None)
    for name in ("highlight_panels", "find_rival", "overtime_kills"):
        monkeypatch.setattr(props, name, lambda *_: ())
    for name in ("regular_customer", "longest_life", "best_of"):
        monkeypatch.setattr(props, name, lambda *_: None)
    planner = props.ResultPlanner(
        tmp_path,
        MagicMock(duration=300.0),
        MagicMock(board_at=290.0),
        MagicMock(),
        tmp_path,
        OpenGate(),
    )

    plan = planner.plan([], [], photographed=photographed)

    assert plan is not None
    assert plan.pattern == kind
