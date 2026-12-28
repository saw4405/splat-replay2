"""夢の長さは固定ではなく、復活までの時間に合わせる。"""

from __future__ import annotations

from typing import cast
from unittest.mock import MagicMock

import pytest

from splat_replay.domain.models.match_reading import MatchReading
from splat_replay.domain.services.match_dream import plan_dreams


def _match(
    knockout: tuple[float, float], hide: tuple[tuple[float, float], ...] = ()
) -> MatchReading:
    return cast(
        MatchReading,
        MagicMock(own_knockouts=(knockout,), hide=(*hide, knockout)),
    )


@pytest.mark.parametrize("seconds", [8.2, 3.6, 2.4])  # ふつう・ドリンク中
def test_dream_lasts_until_just_before_coming_back(seconds: float) -> None:
    (dream,) = plan_dreams(_match((100.0, 100.0 + seconds)))

    assert dream.start < dream.pop < 100 + seconds
    assert 100 + seconds - dream.pop < 0.95
    assert dream.span >= seconds / 2
    # 流すのは、やられた瞬間までの、夢と同じ長さの映像
    assert dream.film_end == pytest.approx(100.12)
    assert dream.film_end - dream.film == pytest.approx(dream.span)


def test_no_dream_when_there_is_no_time_to_see_it() -> None:
    assert plan_dreams(_match((100.0, 101.4))) == ()


def test_previous_map_is_not_shown_in_the_dream() -> None:
    (dream,) = plan_dreams(_match((100.0, 108.2), ((90.0, 95.0),)))

    assert dream.film == pytest.approx(95.3)
