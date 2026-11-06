from __future__ import annotations

import numpy as np
import pytest
from typing import cast
from unittest.mock import AsyncMock, Mock

from splat_replay.application.interfaces import ConfigPort, LoggerPort
from splat_replay.application.interfaces.recording import (
    VideoInputRecoveryPort,
)
from splat_replay.application.services.recording.recording_video_health import (
    RecordingVideoHealthService,
)
from splat_replay.domain.models import as_frame
from splat_replay.infrastructure.adapters.capture.pillarbox_detector import (
    classify_pillarbox_frame,
)


def test_pillarboxed_image_is_detected_without_game_screen_matching() -> None:
    # ゲームのテンプレートを含まない、起動後の一般的な映像も対象にする。
    image = np.zeros((1080, 1920, 3), dtype=np.uint8)
    image[:, 240:-240] = (60, 100, 180)
    original = image.copy()
    assert classify_pillarbox_frame(as_frame(image)) == "pillarboxed"
    np.testing.assert_array_equal(image, original)


def test_dark_home_background_with_visible_icons_is_still_pillarboxed() -> (
    None
):
    image = np.zeros((1080, 1920, 3), dtype=np.uint8)
    image[:, 240:-240] = 20
    image[300:540, 600:1000] = (60, 100, 180)
    assert classify_pillarbox_frame(as_frame(image)) == "pillarboxed"


@pytest.mark.asyncio
async def test_visible_home_screen_repairs_before_any_matchmaking_screen() -> (
    None
):
    image = np.zeros((1080, 1920, 3), dtype=np.uint8)
    image[:, 240:-240] = (60, 100, 180)
    recorder = AsyncMock()
    recorder.reselect_video_input.return_value = True
    config = Mock()
    config.get_capture_device_settings.return_value.name = "Capture"
    service = RecordingVideoHealthService(
        cast(VideoInputRecoveryPort, recorder),
        cast(ConfigPort, config),
        classify_pillarbox_frame,
        cast(LoggerPort, Mock()),
    )
    for step in range(4):
        assert not await service.observe(
            as_frame(image), eligible=lambda: True, now=step * 0.25
        )
    assert await service.observe(
        as_frame(image), eligible=lambda: True, now=1.0
    )
    recorder.reselect_video_input.assert_awaited_once()


@pytest.mark.parametrize(
    "kind,expected",
    [
        ("normal", "visible"),
        ("black", "unknown"),
        ("dark", "unknown"),
        ("dark_center", "unknown"),
        ("one_side", "unknown"),
        ("unequal", "unknown"),
        ("letterbox", "visible"),
        ("thin", "visible"),
        ("narrow", "unknown"),
    ],
)
def test_visible_image_and_ambiguous_inputs_are_distinguished(
    kind: str, expected: str
) -> None:
    image = np.full((1080, 1920, 3), 90, dtype=np.uint8)
    if kind == "black":
        image[:] = 0
    elif kind == "dark":
        image[:] = 8
    elif kind == "dark_center":
        image[:] = 0
        image[:, 240:-240] = 16
    elif kind == "one_side":
        image[:, :240] = 0
    elif kind == "unequal":
        image[:, :240] = 0
        image[:, -300:] = 0
    elif kind == "letterbox":
        image[:135] = 0
        image[-135:] = 0
    elif kind == "thin":
        image[:, :10] = 0
        image[:, -10:] = 0
    elif kind == "narrow":
        image[:, :700] = 0
        image[:, -700:] = 0
    assert classify_pillarbox_frame(as_frame(image)) == expected
