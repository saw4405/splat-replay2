from __future__ import annotations

from collections.abc import Callable
from typing import cast
from unittest.mock import AsyncMock, Mock

import numpy as np
import pytest

from splat_replay.application.interfaces import ConfigPort, LoggerPort
from splat_replay.application.interfaces.recording import (
    VideoInputRecoveryPort,
    VideoInputState,
)
from splat_replay.application.services.recording.recording_video_health import (
    RecordingVideoHealthService,
)
from splat_replay.domain.models import Frame, as_frame


def _frame(value: int) -> Frame:
    return as_frame(np.full((32, 64, 3), value, dtype=np.uint8))


def _service(
    *, enabled: Callable[[], bool] = lambda: True
) -> tuple[RecordingVideoHealthService, AsyncMock, Mock, Mock]:
    recorder = AsyncMock()
    recorder.reselect_video_input.return_value = True
    config = Mock()
    config.get_capture_device_settings.return_value.name = "Capture"
    detector = Mock(return_value="pillarboxed")
    logger = Mock()
    service = RecordingVideoHealthService(
        cast(VideoInputRecoveryPort, recorder),
        cast(ConfigPort, config),
        detector,
        cast(LoggerPort, logger),
        enabled=enabled,
    )
    return service, recorder, detector, logger


@pytest.mark.asyncio
async def test_requires_continuous_pillarbox_and_verifies_recovery_without_game_matching() -> (
    None
):
    service, recorder, detector, logger = _service()
    for step in range(4):
        assert not await service.observe(
            _frame(step), eligible=lambda: True, now=step * 0.25
        )
    assert await service.observe(_frame(4), eligible=lambda: True, now=1.0)
    recorder.reselect_video_input.assert_awaited_once()
    assert recorder.reselect_video_input.await_args is not None
    assert recorder.reselect_video_input.await_args.args == ("Capture",)
    assert recorder.reselect_video_input.await_args.kwargs["can_recover"]()
    # 操作の応答だけでは成功にしない。黒帯なしの映像の継続で確認する。
    assert service._awaiting_verification
    detector.return_value = "visible"
    for step in range(5, 9):
        healthy = _frame(250)
        healthy[16, 16] = step
        await service.observe(healthy, eligible=lambda: True, now=step * 0.25)
        assert service._awaiting_verification
    await service.observe(_frame(250), eligible=lambda: True, now=2.25)
    assert not service._awaiting_verification
    # 正常復旧を確認できた後の別の再発にも対応できる。
    detector.return_value = "pillarboxed"
    for step in range(244, 249):
        await service.observe(
            _frame(step), eligible=lambda: True, now=step * 0.25
        )
    assert recorder.reselect_video_input.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        "unknown_input",
        "ineligible",
        "gap",
        "interrupted",
    ],
)
async def test_ambiguous_or_interrupted_observation_does_not_recover(
    case: str,
) -> None:
    service, recorder, detector, _ = _service()
    if case == "unknown_input":
        detector.return_value = "unknown"
    for index in range(5):
        if case == "interrupted":
            service.interrupt()
        value = index
        await service.observe(
            _frame(value),
            eligible=lambda: case != "ineligible",
            now=index * (1.0 if case == "gap" else 0.25),
        )
    recorder.reselect_video_input.assert_not_awaited()


@pytest.mark.asyncio
async def test_replay_does_not_consume_live_recovery_budget() -> None:
    live = False
    service, recorder, _, _ = _service(enabled=lambda: live)
    for now in range(200):
        await service.observe(
            _frame(now % 200), eligible=lambda: True, now=float(now)
        )
    recorder.reselect_video_input.assert_not_awaited()
    live = True
    for step in range(800, 805):
        await service.observe(
            _frame(step % 200), eligible=lambda: True, now=step * 0.25
        )
    recorder.reselect_video_input.assert_awaited_once()


@pytest.mark.asyncio
async def test_static_home_screen_with_pillarbox_is_recovered() -> None:
    service, recorder, _, _ = _service()
    frame = _frame(90)
    for step in range(5):
        await service.observe(frame, eligible=lambda: True, now=step * 0.25)
    recorder.reselect_video_input.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [False, True])
async def test_persistent_failure_has_cooldown_and_attempt_limit(
    failure: bool,
) -> None:
    service, recorder, _, _ = _service()
    if failure:
        recorder.reselect_video_input.side_effect = RuntimeError(
            "disconnected"
        )
    else:
        recorder.reselect_video_input.return_value = False
    for step in range(800):
        await service.observe(
            _frame(step % 200), eligible=lambda: True, now=step * 0.25
        )
    assert recorder.reselect_video_input.await_count == 2


@pytest.mark.asyncio
async def test_black_or_unknown_frame_is_not_recovery_confirmation() -> None:
    service, _, detector, _ = _service()
    for step in range(5):
        await service.observe(
            _frame(step), eligible=lambda: True, now=step * 0.25
        )
    detector.return_value = "unknown"
    for step in range(5, 20):
        await service.observe(
            _frame(step), eligible=lambda: False, now=step * 0.25
        )
    assert service._awaiting_verification


@pytest.mark.asyncio
async def test_sparse_normal_frames_do_not_confirm_recovery() -> None:
    service, _, detector, _ = _service()
    for step in range(5):
        await service.observe(
            _frame(step), eligible=lambda: True, now=step * 0.25
        )
    assert service._awaiting_verification
    detector.return_value = "visible"
    # 1秒離れた単発の正常画像だけでは連続確認にしない。
    for now in (2.0, 3.0, 4.0):
        await service.observe(_frame(90), eligible=lambda: True, now=now)
        assert service._awaiting_verification


@pytest.mark.asyncio
async def test_stop_during_diagnosis_prevents_input_mutation() -> None:
    service, recorder, detector, _ = _service()
    allowed = True
    for step in range(4):
        await service.observe(
            _frame(step), eligible=lambda: allowed, now=step * 0.25
        )

    def detect_and_stop(frame: Frame) -> VideoInputState:
        nonlocal allowed
        allowed = False
        return "pillarboxed"

    detector.side_effect = detect_and_stop
    assert not await service.observe(
        _frame(4), eligible=lambda: allowed, now=1.0
    )
    recorder.reselect_video_input.assert_not_awaited()
