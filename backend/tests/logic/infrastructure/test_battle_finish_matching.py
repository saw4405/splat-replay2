"""終了検知「Finish!」の判定が、実録画から切り出したフレームで成立することを確かめる。

フレームは 1920x1080 の OpenCV デコード結果で、判定に使うマスク領域だけを残してある。
- 障害(2026-12-16)と 11/28 の10分上限停止は、文字の暗色一致率が V<=50 では85%未満になった例。
- 12/1 の死亡直後の暗転画面は、帯・均一・非暗転の条件を通る通常プレイ中の最難関の誤検知候補。
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import cv2
import pytest

from splat_replay.domain.config import ImageMatchingSettings
from splat_replay.infrastructure.matchers.registry import MatcherRegistry

BACKEND_DIR = Path(__file__).resolve().parents[3]
FIXTURES = (
    Path(__file__).resolve().parents[2] / "fixtures" / "finish_detection"
)


@pytest.fixture(scope="module")
def registry() -> MatcherRegistry:
    settings = ImageMatchingSettings.load_from_yaml(
        BACKEND_DIR / "config" / "image_matching.yaml"
    )
    return MatcherRegistry(settings)


def _match(registry: MatcherRegistry, name: str) -> bool:
    frame = cv2.imread(str(FIXTURES / name))
    assert frame is not None and frame.shape == (1080, 1920, 3)
    return asyncio.run(registry.match("battle_finish", frame))


@pytest.mark.parametrize(
    "fixture",
    ["incident_20261216_365s.png", "timeout_20261128_333s.png"],
)
def test_battle_finish_detected_for_low_text_score_frames(
    registry: MatcherRegistry, fixture: str
) -> None:
    assert _match(registry, fixture) is True


def test_battle_finish_not_detected_for_dark_death_screen(
    registry: MatcherRegistry,
) -> None:
    assert _match(registry, "death_screen_20261201_265s.png") is False
