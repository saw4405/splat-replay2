"""射出まで並べる全試合の、音の配分・勝敗の数・受け渡し。"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from splat_replay.application.interfaces.match_decoration import (
    Lineup,
    LineupMatch,
)
from splat_replay.infrastructure.adapters.decoration.job import Job, JobFolder
from splat_replay.infrastructure.adapters.decoration.lineup import (
    after_opening,
)
from splat_replay.infrastructure.adapters.decoration.painting.lineup import (
    LineupPlan,
    layout,
    shares,
    tally,
)


def _plan(count: int) -> LineupPlan:
    return LineupPlan(Path("sheet.mp4"), 6.4, 6.4, 0, (None,) * count, (), 3.0)


@pytest.mark.parametrize("count", [2, 3, 10, 21])
def test_sound_follows_the_size_and_ends_with_this_match_only(
    count: int,
) -> None:
    plan = _plan(count)
    own = [shares(plan, i / 50)[0] for i in range(round(plan.end * 50) + 2)]

    assert own[0] == pytest.approx(1 / count)  # 並んでいる間は、どの試合も同じ
    assert own == sorted(own)
    assert shares(plan, plan.end) == (1.0, 0.0)
    middle = shares(plan, 10.0)
    assert middle[0] + middle[1] * (count - 1) == pytest.approx(1)


@pytest.mark.parametrize("count", range(2, 30))
def test_no_match_is_hidden_behind_the_front_screen(count: int) -> None:
    first, side, front = layout(count)

    for boxes in (first, (*side, front)):
        for i, (x, y, w, h) in enumerate(boxes):
            assert x >= 0 and y >= 0
            assert x + w <= 1920.01 and y + h <= 1080.01
            for a, b, c, d in boxes[:i]:
                apart = (
                    x >= a + c - 0.01
                    or a >= x + w - 0.01
                    or y >= b + d - 0.01
                    or b >= y + h - 0.01
                )
                assert apart


def test_first_match_comes_forward_clear_of_the_white_screen() -> None:
    usual = after_opening(_plan(5), 4.92)
    early = after_opening(replace(_plan(5), white=3.78, zoom=1.5), 3.82)

    # 白くなる前に前へ出終わるか、白が明けた後、ブキ名が出る前に出終わる
    assert usual.zoom == pytest.approx(4.72)
    assert early.zoom == pytest.approx(4.28)


def test_tally_is_not_guessed_when_a_result_is_unknown() -> None:
    assert tally((True, False, True, None), 3) == "2勝1敗"
    assert tally((True, None, True), 2) == "全3試合"
    assert tally((True, False), 0) == "全2試合"


def test_lineup_survives_the_handover_to_the_worker(tmp_path: Path) -> None:
    lineup = Lineup(
        1,
        (
            LineupMatch(tmp_path / "ガチエリア_1.mkv", False),
            LineupMatch(tmp_path / "2.mkv", None),
        ),
    )
    job = Job(
        tmp_path,
        tmp_path,
        tmp_path,
        tmp_path,
        0,
        "試合",
        lineup=lineup,
        lineup_folder=tmp_path,
    )
    folder = JobFolder(tmp_path)

    folder.write_job(job)

    assert folder.read_job() == job
