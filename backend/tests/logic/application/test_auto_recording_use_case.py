from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator
from dataclasses import replace
from datetime import datetime
from typing import Awaitable, Callable, cast

import numpy as np
import pytest
from unittest.mock import AsyncMock, Mock

from splat_replay.application.interfaces import (
    AudioInputHealthCheckResult,
    CaptureDevicePort,
    CapturePort,
    LoggerPort,
)
from splat_replay.application.services.recording.frame_capture_producer import (
    CapturedFrame,
    FrameCaptureProducer,
)
from splat_replay.application.services.recording.frame_processing_service import (
    FrameProcessingService,
)
from splat_replay.application.services.recording.commands import (
    RecordingCommand,
)
from splat_replay.application.services.recording.recording_context import (
    MatchRateCandidate,
    RecordingContext,
    SessionPhase,
)
from splat_replay.application.services.recording.publisher_worker import (
    PublisherWorker,
)
from splat_replay.application.services.recording.phase_handler_registry import (
    PhaseHandlerRegistry,
)
from splat_replay.application.services.recording.recording_session_service import (
    RecordingSessionService,
)
from splat_replay.application.use_cases.auto_recording_use_case import (
    AutoRecordingUseCase,
)
from splat_replay.domain.models import (
    Frame,
    Match,
    RecordingMetadata,
    SwitchPowerMonitor,
    SwitchPowerState,
    XP,
)
from splat_replay.domain.services import RecordState
from splat_replay.application.services.recording.recording_video_health import (
    RecordingVideoHealthService,
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "state,matching,power,eligible",
    [
        (RecordState.STOPPED, False, SwitchPowerState.ARMED, True),
        (RecordState.RECORDING, False, SwitchPowerState.ARMED, False),
        (RecordState.PAUSED, False, SwitchPowerState.ARMED, False),
        (RecordState.STOPPED, True, SwitchPowerState.ARMED, False),
        (
            RecordState.STOPPED,
            False,
            SwitchPowerState.WAITING_FOR_POWER_ON,
            False,
        ),
    ],
)
async def test_video_repair_is_only_eligible_in_armed_standby(
    state: RecordState,
    matching: bool,
    power: SwitchPowerState,
    eligible: bool,
) -> None:
    context = RecordingContext()
    if matching:
        context = replace(
            context,
            metadata=replace(context.metadata, started_at=datetime.now()),
        )
    session = _SessionSpy(events=[])
    session.state = state
    health = Mock(spec=RecordingVideoHealthService)
    health.observe = AsyncMock(return_value=True)
    phases = _PhaseHandlersSpy(drained_context=context, events=[])
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, object()),
        phase_handlers=cast(PhaseHandlerRegistry, phases),
        context=context,
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, object()),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
        video_health=health,
    )
    use_case._power_monitor = SwitchPowerMonitor(state=power)
    frame = cast(Frame, np.ones((8, 8, 3), dtype=np.uint8))
    await use_case._process_armed_frame(frame)
    assert health.observe.await_args is not None
    assert health.observe.await_args.kwargs["eligible"]() is eligible
    # 再選択した境界の古いフレームを、試合開始などの通常解析へ流さない。
    assert phases.handled_frames == []


class _LoggerStub:
    def debug(self, event: str, **kw: object) -> None:
        return None

    def info(self, event: str, **kw: object) -> None:
        return None

    def warning(self, event: str, **kw: object) -> None:
        return None

    def error(self, event: str, **kw: object) -> None:
        return None

    def exception(self, event: str, **kw: object) -> None:
        return None


class _PhaseHandlersSpy:
    def __init__(
        self,
        *,
        drained_context: RecordingContext,
        events: list[str],
    ) -> None:
        self._drained_context = drained_context
        self._events = events
        self.drain_contexts: list[RecordingContext] = []
        self.cancel_calls = 0
        self.handle_frame_calls = 0
        self.handled_frames: list[Frame] = []

    async def handle_frame(
        self,
        frame: Frame,
        context: RecordingContext,
        state: RecordState,
        captured_at: float | None = None,
    ) -> RecordingCommand:
        _ = state
        self.handle_frame_calls += 1
        self.handled_frames.append(frame)
        return RecordingCommand.none(context)

    async def drain_weapon_detection_completed(
        self, context: RecordingContext
    ) -> RecordingContext:
        self._events.append("drain")
        self.drain_contexts.append(context)
        return self._drained_context

    def cancel_background_tasks(self) -> None:
        self._events.append("cancel")
        self.cancel_calls += 1


class _CaptureIntervalSpy:
    def __init__(self) -> None:
        self.intervals: list[float] = []

    def set_capture_interval(self, interval_seconds: float) -> None:
        self.intervals.append(interval_seconds)


class _SessionSpy:
    state: RecordState

    def __init__(self, *, events: list[str]) -> None:
        self._events = events
        self.updated_contexts: list[RecordingContext] = []
        self.context_at_stop: RecordingContext | None = None
        self.result_frame_at_stop: Frame | None = None
        self.state = RecordState.RECORDING
        self.audio_health_checks = 0
        self.transcription_preparations = 0
        self.audio_observation_starts = 0
        self.audio_observation_started = asyncio.Event()
        self.audio_observation_closed = asyncio.Event()
        self.audio_health_results: list[AudioInputHealthCheckResult] = []
        self.audio_health_events: asyncio.Queue[
            AudioInputHealthCheckResult
        ] = asyncio.Queue()
        self.audio_observation_results: asyncio.Queue[
            AudioInputHealthCheckResult
        ] = asyncio.Queue()
        self.recording_starts = 0
        self.has_unfinished_stop = False

    @property
    def context(self) -> RecordingContext:
        return (
            self.updated_contexts[-1]
            if self.updated_contexts
            else RecordingContext()
        )

    def update_context(self, context: RecordingContext) -> None:
        self._events.append("update")
        self.updated_contexts.append(context)

    async def check_audio_health(self) -> None:
        self.audio_health_checks += 1

    async def observe_audio_health(
        self,
    ) -> AsyncGenerator[AudioInputHealthCheckResult, None]:
        self.audio_observation_starts += 1
        self.audio_observation_started.set()
        try:
            while True:
                yield await self.audio_observation_results.get()
        finally:
            self.audio_observation_closed.set()

    def publish_audio_health_result(
        self, result: AudioInputHealthCheckResult
    ) -> None:
        self.audio_health_results.append(result)
        self.audio_health_events.put_nowait(result)

    async def prepare_transcription(self) -> None:
        self.transcription_preparations += 1

    async def start(self) -> None:
        self.recording_starts += 1
        self.state = RecordState.RECORDING

    async def pause(self) -> None:
        self.state = RecordState.PAUSED

    async def resume(self) -> None:
        self.state = RecordState.RECORDING

    async def cancel(self) -> None:
        self.state = RecordState.STOPPED

    async def reset_metadata(self) -> None:
        return None

    async def stop(
        self, get_result_frame: Callable[[], Awaitable[Frame | None]]
    ) -> None:
        self._events.append("stop")
        self.context_at_stop = self.updated_contexts[-1]
        self.result_frame_at_stop = await get_result_frame()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "phase,state,elapsed,expected,unfinished",
    [
        (SessionPhase.MATCHING, RecordState.STOPPED, 119.0, "wait", False),
        (SessionPhase.MATCHING, RecordState.STOPPED, 121.0, "reset", False),
        (SessionPhase.MATCHING, RecordState.STOPPED, 121.0, "wait", True),
        (SessionPhase.POST_FINISH, RecordState.PAUSED, 59.0, "wait", False),
        (SessionPhase.POST_FINISH, RecordState.PAUSED, 60.0, "stop", False),
        (SessionPhase.RESULT, RecordState.RECORDING, 11.0, "stop", False),
        (SessionPhase.RESULT, RecordState.STOPPED, 11.0, "reset", False),
        (SessionPhase.RESULT, RecordState.STOPPED, 11.0, "wait", True),
        (SessionPhase.STANDBY, RecordState.STOPPED, 10000.0, "wait", False),
    ],
)
async def test_phase_timeout_recovers_or_saves(
    phase: SessionPhase,
    state: RecordState,
    elapsed: float,
    expected: str,
    unfinished: bool,
) -> None:
    frame = cast(Frame, np.ones((8, 8, 3), dtype=np.uint8))
    context = RecordingContext()
    if phase is SessionPhase.MATCHING:
        context = replace(
            context,
            metadata=replace(context.metadata, started_at=datetime.now()),
        )
    elif phase is SessionPhase.POST_FINISH:
        context = replace(context, finish=True)
    elif phase is SessionPhase.RESULT:
        context = replace(context, result_frame=frame)
    session = _SessionSpy(events=[])
    session.state = state
    session.has_unfinished_stop = unfinished

    async def reset_metadata() -> None:
        session.update_context(RecordingContext())

    reset_metadata_mock = AsyncMock(side_effect=reset_metadata)
    stop_mock = AsyncMock()
    setattr(session, "reset_metadata", reset_metadata_mock)
    setattr(session, "stop", stop_mock)
    phases = _PhaseHandlersSpy(drained_context=context, events=[])
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, object()),
        phase_handlers=cast(PhaseHandlerRegistry, phases),
        context=context,
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, object()),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
    )
    await use_case._process_armed_frame(frame)
    assert use_case._phase_started_at is not None
    use_case._phase_started_at -= elapsed
    await use_case._process_armed_frame(frame)
    assert reset_metadata_mock.await_count == (1 if expected == "reset" else 0)
    assert stop_mock.await_count == (1 if expected == "stop" else 0)
    if expected == "reset":
        assert use_case._context.phase(session.state) is SessionPhase.STANDBY
    elif unfinished and phase is SessionPhase.RESULT:
        assert use_case._context.result_frame is frame
    elif unfinished:
        assert use_case._context.metadata.started_at is not None


@pytest.mark.asyncio
async def test_paused_game_stops_at_recording_time_limit() -> None:
    frame = cast(Frame, np.ones((8, 8, 3), dtype=np.uint8))
    context = RecordingContext(
        metadata=RecordingMetadata(started_at=datetime.now()),
        battle_started_at=1.0,
    )
    session = _SessionSpy(events=[])
    session.state = RecordState.PAUSED
    stop_mock = AsyncMock()
    setattr(session, "stop", stop_mock)
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, object()),
        phase_handlers=cast(
            PhaseHandlerRegistry,
            _PhaseHandlersSpy(drained_context=context, events=[]),
        ),
        context=context,
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, object()),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
    )
    await use_case._process_armed_frame(frame)
    assert use_case._recording_started_at is not None
    use_case._recording_started_at -= 601
    await use_case._process_armed_frame(frame)
    stop_mock.assert_awaited_once()


def test_is_reset_context_returns_true_for_default_context() -> None:
    assert AutoRecordingUseCase._is_reset_context(RecordingContext()) is True


def test_is_reset_context_returns_false_when_rate_candidates_exist() -> None:
    context = RecordingContext(
        rate_candidates=(MatchRateCandidate(Match.X, XP(2219.8)),)
    )

    assert AutoRecordingUseCase._is_reset_context(context) is False


@pytest.mark.asyncio
async def test_audio_observation_stops_on_ok_and_restarts_after_power_cycle() -> (
    None
):
    session = _SessionSpy(events=[])
    session.state = RecordState.STOPPED
    session.audio_observation_results.put_nowait(
        AudioInputHealthCheckResult(
            input_name="Mic",
            status="silent",
            healthy=False,
            short_message="silent",
            details="silent",
            peak_db=None,
        )
    )
    session.audio_observation_results.put_nowait(
        AudioInputHealthCheckResult(
            input_name="Mic",
            status="ok",
            healthy=True,
            short_message="",
            details="ok",
            peak_db=-12.0,
        )
    )
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, object()),
        phase_handlers=cast(PhaseHandlerRegistry, object()),
        context=RecordingContext(),
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, object()),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
    )
    use_case._power_monitor = SwitchPowerMonitor(state=SwitchPowerState.ARMED)

    await use_case._refresh_audio_health_for_power_state()
    task = use_case._audio_observation_task
    assert task is not None
    silent = await asyncio.wait_for(session.audio_health_events.get(), 0.5)
    healthy = await asyncio.wait_for(session.audio_health_events.get(), 0.5)
    await task
    assert (silent.status, healthy.status) == ("silent", "ok")

    use_case._sync_audio_observation(SessionPhase.MATCHING)
    use_case._sync_audio_observation(SessionPhase.STANDBY)
    assert session.audio_observation_starts == 1

    use_case._power_monitor = SwitchPowerMonitor(
        state=SwitchPowerState.WAITING_FOR_POWER_ON
    )
    await use_case._refresh_audio_health_for_power_state()
    assert use_case._audio_health_last_status is None
    session.audio_observation_results.put_nowait(
        AudioInputHealthCheckResult(
            input_name="Mic",
            status="silent",
            healthy=False,
            short_message="silent",
            details="silent",
            peak_db=None,
        )
    )
    use_case._power_monitor = SwitchPowerMonitor(state=SwitchPowerState.ARMED)
    await use_case._refresh_audio_health_for_power_state()
    restarted = await asyncio.wait_for(session.audio_health_events.get(), 0.5)
    assert restarted.status == "silent"
    assert session.audio_observation_starts == 2
    use_case._request_stop_audio_observation()
    await use_case._reap_audio_observations()


@pytest.mark.asyncio
async def test_initial_audio_observation_survives_repeated_standby_sync_before_result() -> (
    None
):
    session = _SessionSpy(events=[])
    session.state = RecordState.STOPPED
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, object()),
        phase_handlers=cast(PhaseHandlerRegistry, object()),
        context=RecordingContext(),
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, object()),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
    )
    use_case._power_monitor = SwitchPowerMonitor(state=SwitchPowerState.ARMED)

    await use_case._refresh_audio_health_for_power_state()
    observation_task = use_case._audio_observation_task
    assert observation_task is not None
    await asyncio.wait_for(session.audio_observation_started.wait(), 0.5)

    use_case._sync_audio_observation(SessionPhase.STANDBY)
    use_case._sync_audio_observation(SessionPhase.STANDBY)

    assert use_case._audio_observation_task is observation_task
    assert not session.audio_observation_closed.is_set()
    assert session.audio_observation_starts == 1
    assert use_case._audio_health_initial_window_pending is True

    session.audio_observation_results.put_nowait(
        AudioInputHealthCheckResult(
            input_name="Mic",
            status="silent",
            healthy=False,
            short_message="silent",
            details="silent",
            peak_db=None,
        )
    )
    observed = await asyncio.wait_for(session.audio_health_events.get(), 0.5)
    assert observed.status == "silent"
    assert use_case._audio_health_initial_window_pending is False

    use_case._request_stop_audio_observation()
    await use_case._reap_audio_observations()


@pytest.mark.asyncio
async def test_unconfirmed_initial_audio_does_not_restart_after_matching() -> (
    None
):
    session = _SessionSpy(events=[])
    session.state = RecordState.STOPPED
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, object()),
        phase_handlers=cast(PhaseHandlerRegistry, object()),
        context=RecordingContext(),
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, object()),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
    )
    use_case._power_monitor = SwitchPowerMonitor(state=SwitchPowerState.ARMED)

    await use_case._refresh_audio_health_for_power_state()
    await asyncio.wait_for(session.audio_observation_started.wait(), 0.5)
    use_case._sync_audio_observation(SessionPhase.MATCHING)
    await asyncio.wait_for(session.audio_observation_closed.wait(), 0.5)
    use_case._sync_audio_observation(SessionPhase.STANDBY)

    assert session.audio_observation_starts == 1
    assert session.audio_health_events.empty()
    await use_case._reap_audio_observations()


@pytest.mark.asyncio
async def test_matching_start_does_not_wait_for_audio_disconnect_cleanup() -> (
    None
):
    class _BlockingCloseSession(_SessionSpy):
        def __init__(self) -> None:
            super().__init__(events=[])
            self.close_started = asyncio.Event()
            self.allow_close = asyncio.Event()
            self.waiting_for_next = asyncio.Event()

        async def observe_audio_health(
            self,
        ) -> AsyncGenerator[AudioInputHealthCheckResult, None]:
            self.audio_observation_starts += 1
            try:
                yield await self.audio_observation_results.get()
                self.waiting_for_next.set()
                while True:
                    yield await self.audio_observation_results.get()
            finally:
                self.close_started.set()
                await self.allow_close.wait()

    matching_context = RecordingContext(
        metadata=RecordingMetadata(started_at=datetime(2026, 10, 1))
    )

    class _MatchingHandler(_PhaseHandlersSpy):
        async def handle_frame(
            self,
            frame: Frame,
            context: RecordingContext,
            state: RecordState,
            captured_at: float | None = None,
        ) -> RecordingCommand:
            return RecordingCommand.start_recording(matching_context)

    session = _BlockingCloseSession()
    session.state = RecordState.STOPPED
    session.audio_observation_results.put_nowait(
        AudioInputHealthCheckResult(
            input_name="Mic",
            status="silent",
            healthy=False,
            short_message="silent",
            details="silent",
            peak_db=None,
        )
    )
    phase_handlers = _MatchingHandler(
        drained_context=RecordingContext(), events=[]
    )
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, object()),
        phase_handlers=cast(PhaseHandlerRegistry, phase_handlers),
        context=RecordingContext(),
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, object()),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
    )
    use_case._power_monitor = SwitchPowerMonitor(state=SwitchPowerState.ARMED)
    use_case._audio_health_last_status = "silent"
    use_case._sync_audio_observation(SessionPhase.STANDBY)
    published = await asyncio.wait_for(session.audio_health_events.get(), 0.5)
    await asyncio.wait_for(session.waiting_for_next.wait(), 0.5)

    await asyncio.wait_for(
        use_case._process_armed_frame(np.zeros((2, 2, 3), dtype=np.uint8)),
        0.5,
    )
    await asyncio.wait_for(session.close_started.wait(), 0.5)
    assert published.status == "silent"
    assert session.recording_starts == 1
    assert len(session.audio_health_results) == 1

    use_case._context = RecordingContext()
    session.state = RecordState.STOPPED
    session.audio_observation_results.put_nowait(
        AudioInputHealthCheckResult(
            input_name="Mic",
            status="silent",
            healthy=False,
            short_message="silent",
            details="silent",
            peak_db=None,
        )
    )
    use_case._sync_audio_observation(SessionPhase.STANDBY)
    resumed = await asyncio.wait_for(session.audio_health_events.get(), 0.5)
    assert resumed.status == "silent"
    assert session.audio_observation_starts == 2

    session.allow_close.set()
    use_case._request_stop_audio_observation()
    await use_case._reap_audio_observations()


@pytest.mark.asyncio
async def test_stop_recording_drains_weapon_detection_before_save_once() -> (
    None
):
    events: list[str] = []
    initial_context = RecordingContext(battle_started_at=1.0)
    drained_context = replace(
        initial_context,
        metadata=RecordingMetadata(
            allies=("known_ally_1", "", "", ""),
            enemies=("", "known_enemy_2", "", ""),
        ),
        weapon_detection_attempts=1,
    )
    session = _SessionSpy(events=events)
    phase_handlers = _PhaseHandlersSpy(
        drained_context=drained_context,
        events=events,
    )
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, object()),
        phase_handlers=cast(PhaseHandlerRegistry, phase_handlers),
        context=initial_context,
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, object()),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
    )

    await use_case._handle_stop_recording()

    assert phase_handlers.drain_contexts == [initial_context]
    assert session.updated_contexts == [drained_context]
    assert session.context_at_stop == drained_context
    assert phase_handlers.cancel_calls == 1
    assert events == ["drain", "update", "stop", "cancel"]


@pytest.mark.asyncio
async def test_stop_recording_handles_result_frame_without_context_equality() -> (
    None
):
    events: list[str] = []
    frame = np.zeros((2, 2, 3), dtype=np.uint8)
    initial_context = RecordingContext(
        battle_started_at=1.0,
        result_frame=frame,
    )
    drained_context = replace(
        initial_context,
        weapon_detection_done=True,
    )
    session = _SessionSpy(events=events)
    session.update_context(initial_context)
    phase_handlers = _PhaseHandlersSpy(
        drained_context=drained_context,
        events=events,
    )
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, object()),
        phase_handlers=cast(PhaseHandlerRegistry, phase_handlers),
        context=initial_context,
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, object()),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
    )

    await use_case._handle_stop_recording()

    assert len(phase_handlers.drain_contexts) == 1
    assert phase_handlers.drain_contexts[0] is initial_context
    assert len(session.updated_contexts) == 2
    assert session.updated_contexts[0] is initial_context
    assert session.updated_contexts[1].weapon_detection_done is True
    assert session.updated_contexts[1].result_frame is frame
    assert session.context_at_stop is not None
    assert session.context_at_stop.weapon_detection_done is True
    assert session.context_at_stop.result_frame is frame
    assert session.result_frame_at_stop is frame
    assert phase_handlers.cancel_calls == 1
    assert events == ["update", "drain", "update", "stop", "cancel"]


class _CapturedFrameProcessor:
    async def acquire_frame(self) -> Frame | None:
        raise NotImplementedError

    async def acquire_captured_frame(self) -> CapturedFrame | None:
        frame = await self.acquire_frame()
        return CapturedFrame(frame, 1000.0) if frame is not None else None


class _DummyFrameProcessorWithException(_CapturedFrameProcessor):
    def __init__(
        self,
        frames: list[Frame | None],
        on_second_call: Callable[[], None] | None = None,
    ) -> None:
        self._frames = list(frames)
        self.observe_power_off_calls = 0
        self.on_second_call = on_second_call

    async def acquire_frame(self) -> Frame | None:
        return self._frames.pop(0) if self._frames else None

    async def observe_power_off(
        self,
        frame: Frame,
        last_check: float,
        check_interval_seconds: float = 5.0,
    ) -> tuple[float, bool | None]:
        _ = frame, check_interval_seconds
        self.observe_power_off_calls += 1
        if self.observe_power_off_calls == 1:
            raise RuntimeError("Simulated crash in OpenCV frame check")
        if self.observe_power_off_calls == 2 and self.on_second_call:
            self.on_second_call()
        return last_check, False


@pytest.mark.asyncio
async def test_main_loop_recovers_from_analysis_exception() -> None:
    events: list[str] = []
    frame1 = np.zeros((2, 2, 3), dtype=np.uint8)
    frame2 = np.ones((2, 2, 3), dtype=np.uint8)
    frame3 = np.ones((2, 2, 3), dtype=np.uint8) * 2
    processor = _DummyFrameProcessorWithException(
        [frame1, frame2, frame3, None]
    )

    session = _SessionSpy(events=events)
    session.state = RecordState.STOPPED

    phase_handlers = _PhaseHandlersSpy(
        drained_context=RecordingContext(),
        events=events,
    )

    class _FrameProcessorStub(_CapturedFrameProcessor):
        def __init__(self, impl: _DummyFrameProcessorWithException) -> None:
            self._impl = impl

        async def acquire_frame(self) -> Frame | None:
            return await self._impl.acquire_frame()

        async def observe_power_off(
            self,
            frame: Frame,
            last_check: float,
            check_interval_seconds: float = 5.0,
        ) -> tuple[float, bool | None]:
            return await self._impl.observe_power_off(
                frame, last_check, check_interval_seconds
            )

    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(
            FrameProcessingService, _FrameProcessorStub(processor)
        ),
        phase_handlers=cast(PhaseHandlerRegistry, phase_handlers),
        context=RecordingContext(),
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, object()),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
    )

    processor.on_second_call = lambda: use_case._stop_event.set()
    await use_case._run_main_loop()
    use_case._request_stop_audio_observation()
    await use_case._reap_audio_observations()

    assert processor.observe_power_off_calls == 2


class _PowerCycleFrameProcessor(_CapturedFrameProcessor):
    def __init__(self, observations: list[bool]) -> None:
        self._observations = list(observations)
        self._next_index = 0
        self.power_off_events = 0
        self.check_intervals: list[float] = []
        self.use_case: AutoRecordingUseCase | None = None

    async def acquire_frame(self) -> Frame | None:
        await asyncio.sleep(0)
        return np.zeros((2, 2, 3), dtype=np.uint8)

    async def observe_power_off(
        self,
        frame: Frame,
        last_check: float,
        check_interval_seconds: float = 5.0,
    ) -> tuple[float, bool | None]:
        _ = frame
        self.check_intervals.append(check_interval_seconds)
        observation = self._observations[self._next_index]
        self._next_index += 1
        if self._next_index == len(self._observations):
            assert self.use_case is not None
            self.use_case._stop_event.set()
        return last_check, observation

    def publish_power_off_detected(self, final: bool = False) -> None:
        assert final is True
        self.power_off_events += 1


@pytest.mark.asyncio
async def test_transcription_preparation_failure_does_not_stop_power_monitoring() -> (
    None
):
    class _FailingSession(_SessionSpy):
        def __init__(self, *, events: list[str]) -> None:
            super().__init__(events=events)
            self.preparation_attempts = 0

        async def prepare_transcription(self) -> None:
            self.preparation_attempts += 1
            raise RuntimeError("transcription unavailable")

    events: list[str] = []
    session = _FailingSession(events=events)
    session.state = RecordState.STOPPED
    session.audio_observation_results.put_nowait(
        AudioInputHealthCheckResult(
            input_name="Mic",
            status="silent",
            healthy=False,
            short_message="silent",
            details="silent",
            peak_db=None,
        )
    )
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, object()),
        phase_handlers=cast(PhaseHandlerRegistry, object()),
        context=RecordingContext(),
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, object()),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
    )
    use_case._power_monitor = SwitchPowerMonitor(state=SwitchPowerState.ARMED)

    await use_case._refresh_audio_health_for_power_state()
    assert use_case._transcription_preparation_task is not None
    await use_case._transcription_preparation_task
    observed = await asyncio.wait_for(session.audio_health_events.get(), 0.5)
    use_case._request_stop_audio_observation()
    await use_case._reap_audio_observations()

    assert use_case.power_status() is SwitchPowerState.ARMED
    assert session.preparation_attempts == 1
    assert observed.status == "silent"


@pytest.mark.asyncio
async def test_main_loop_rearms_for_three_power_cycles() -> None:
    events: list[str] = []
    observations = [
        *([False] * 3),
        *([True] * 6),
        *([False] * 3),
        *([True] * 3),
        *([False] * 3),
        *([True] * 3),
        *([False] * 3),
    ]
    processor = _PowerCycleFrameProcessor(observations)
    session = _SessionSpy(events=events)
    session.state = RecordState.STOPPED
    phase_handlers = _PhaseHandlersSpy(
        drained_context=RecordingContext(), events=events
    )
    capture_producer = _CaptureIntervalSpy()
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, processor),
        phase_handlers=cast(PhaseHandlerRegistry, phase_handlers),
        context=RecordingContext(),
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, capture_producer),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
    )
    processor.use_case = use_case

    saw_power_off = await use_case._run_main_loop()
    assert use_case._transcription_preparation_task is not None
    await use_case._transcription_preparation_task
    use_case._request_stop_audio_observation()
    await use_case._reap_audio_observations()

    assert saw_power_off is True
    assert use_case.power_status() is SwitchPowerState.ARMED
    assert processor.power_off_events == 3
    assert session.audio_health_checks == 3
    assert session.transcription_preparations == 4
    assert phase_handlers.handle_frame_calls > 0
    assert processor.check_intervals == [
        *([0.0] * 3),
        *([5.0] * 3),
        *([0.0] * 6),
        *([5.0] * 3),
        *([0.0] * 3),
        *([5.0] * 3),
        *([0.0] * 3),
    ]
    assert capture_producer.intervals == [0.0, 1.0, 0.0, 1.0, 0.0, 1.0, 0.0]


@pytest.mark.asyncio
async def test_main_loop_replays_all_frames_used_to_confirm_power_on() -> None:
    events: list[str] = []
    on_candidate_frames = [
        np.full((2, 2, 3), fill_value=value, dtype=np.uint8)
        for value in (1, 2, 3)
    ]

    class _OnCandidateFrameProcessor(_CapturedFrameProcessor):
        def __init__(self) -> None:
            self.frames = list(on_candidate_frames)
            self.use_case: AutoRecordingUseCase | None = None

        async def acquire_frame(self) -> Frame | None:
            if self.frames:
                return self.frames.pop(0)
            assert self.use_case is not None
            self.use_case._stop_event.set()
            return None

        async def observe_power_off(
            self,
            frame: Frame,
            last_check: float,
            check_interval_seconds: float = 5.0,
        ) -> tuple[float, bool | None]:
            _ = frame, check_interval_seconds
            return last_check, False

    processor = _OnCandidateFrameProcessor()
    session = _SessionSpy(events=events)
    session.state = RecordState.STOPPED
    phase_handlers = _PhaseHandlersSpy(
        drained_context=RecordingContext(), events=events
    )
    capture_producer = _CaptureIntervalSpy()
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, processor),
        phase_handlers=cast(PhaseHandlerRegistry, phase_handlers),
        context=RecordingContext(),
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, capture_producer),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
    )
    use_case._last_record_state = RecordState.STOPPED
    processor.use_case = use_case

    await use_case._run_main_loop()

    assert len(phase_handlers.handled_frames) == 3
    assert all(
        handled is expected
        for handled, expected in zip(
            phase_handlers.handled_frames,
            on_candidate_frames,
            strict=True,
        )
    )
    assert capture_producer.intervals == [0.0]


@pytest.mark.asyncio
@pytest.mark.parametrize("emit_frame", [False, True])
async def test_capture_disconnect_does_not_publish_power_off(
    emit_frame: bool,
) -> None:
    events: list[str] = []

    class _NoFrameProcessor(_CapturedFrameProcessor):
        def __init__(self) -> None:
            self.power_off_events = 0

        async def acquire_frame(self) -> Frame | None:
            return np.zeros((2, 2, 3), dtype=np.uint8) if emit_frame else None

        def publish_power_off_detected(self, final: bool = False) -> None:
            _ = final
            self.power_off_events += 1

    class _DisconnectedDevice:
        def is_connected(self) -> bool:
            use_case._stop_event.set()
            return False

    processor = _NoFrameProcessor()
    session = _SessionSpy(events=events)
    session.state = RecordState.STOPPED
    phase_handlers = _PhaseHandlersSpy(
        drained_context=RecordingContext(), events=events
    )
    capture_producer = _CaptureIntervalSpy()
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, processor),
        phase_handlers=cast(PhaseHandlerRegistry, phase_handlers),
        context=RecordingContext(),
        capture=cast(CapturePort, object()),
        capture_producer=cast(FrameCaptureProducer, capture_producer),
        publisher_worker=cast(PublisherWorker, object()),
        logger=cast(LoggerPort, _LoggerStub()),
        capture_device=cast(CaptureDevicePort, _DisconnectedDevice()),
    )

    saw_power_off = await use_case._run_main_loop()

    assert saw_power_off is False
    assert use_case.power_status() is SwitchPowerState.CAPTURE_DISCONNECTED
    assert processor.power_off_events == 0
    assert phase_handlers.handled_frames == []
    assert session.audio_health_checks == 1
    assert session.transcription_preparations == 0
    assert capture_producer.intervals == [1.0]


@pytest.mark.asyncio
@pytest.mark.parametrize("quit_after_failure", [False, True])
async def test_background_recorder_retries_after_setup_failure(
    quit_after_failure: bool,
) -> None:
    events: list[str] = []
    cleanup_completed = False

    class _RetrySession(_SessionSpy):
        def __init__(self) -> None:
            super().__init__(events=events)
            self.state = RecordState.STOPPED
            self.setup_calls = 0

        async def setup(self) -> None:
            self.setup_calls += 1
            if self.setup_calls == 1:
                raise RuntimeError("OBS unavailable")

        async def teardown(self) -> None:
            nonlocal cleanup_completed
            cleanup_completed = True

    class _Capture:
        def setup(self) -> None:
            return None

        def teardown(self) -> None:
            return None

    class _Worker:
        def set_capture_interval(self, interval_seconds: float) -> None:
            _ = interval_seconds

        def start(self) -> None:
            return None

        def stop(self) -> None:
            return None

    session = _RetrySession()
    phase_handlers = _PhaseHandlersSpy(
        drained_context=RecordingContext(), events=events
    )
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, session),
        frame_processor=cast(FrameProcessingService, object()),
        phase_handlers=cast(PhaseHandlerRegistry, phase_handlers),
        context=RecordingContext(),
        capture=cast(CapturePort, _Capture()),
        capture_producer=cast(FrameCaptureProducer, _Worker()),
        publisher_worker=cast(PublisherWorker, _Worker()),
        logger=cast(LoggerPort, _LoggerStub()),
        background_retry_delay_seconds=0.0,
    )

    async def stop_after_retry(*, continuous: bool = True) -> bool:
        _ = continuous
        use_case.force_stop()
        return False

    original_run_main_loop = use_case._run_main_loop

    async def run_main_loop_after_setup(*, continuous: bool = True) -> bool:
        if session.setup_calls >= 2:
            return await stop_after_retry(continuous=continuous)
        return await original_run_main_loop(continuous=continuous)

    use_case._run_main_loop = (  # type: ignore[method-assign]
        run_main_loop_after_setup
    )

    def maintenance_check() -> bool:
        if quit_after_failure and session.setup_calls == 1:
            assert cleanup_completed
            use_case.force_stop()
            return True
        return False

    use_case.maintenance_check = maintenance_check

    assert await use_case.start_background() is True
    task = use_case._task
    assert task is not None
    await asyncio.wait_for(task, timeout=1)

    assert session.setup_calls == (1 if quit_after_failure else 2)
    assert use_case.status() == "stopped"


@pytest.mark.asyncio
async def test_stop_background_waits_for_recorder_cleanup() -> None:
    events: list[str] = []
    setup_completed = asyncio.Event()

    class _Session:
        state = RecordState.STOPPED

        async def setup(self) -> None:
            events.append("session_setup")

        async def teardown(self) -> None:
            events.append("session_teardown")

    class _Capture:
        def setup(self) -> None:
            events.append("capture_setup")
            setup_completed.set()

        def teardown(self) -> None:
            events.append("capture_teardown")

    class _Worker:
        def __init__(self, name: str) -> None:
            self.name = name

        def set_capture_interval(self, interval_seconds: float) -> None:
            events.append(f"{self.name}_interval_{interval_seconds:.1f}")

        def start(self) -> None:
            events.append(f"{self.name}_start")

        def stop(self) -> None:
            events.append(f"{self.name}_stop")

    class _NoFrameProcessor(_CapturedFrameProcessor):
        async def acquire_frame(self) -> Frame | None:
            return None

    phase_handlers = _PhaseHandlersSpy(
        drained_context=RecordingContext(), events=events
    )
    use_case = AutoRecordingUseCase(
        session_service=cast(RecordingSessionService, _Session()),
        frame_processor=cast(FrameProcessingService, _NoFrameProcessor()),
        phase_handlers=cast(PhaseHandlerRegistry, phase_handlers),
        context=RecordingContext(),
        capture=cast(CapturePort, _Capture()),
        capture_producer=cast(FrameCaptureProducer, _Worker("capture")),
        publisher_worker=cast(PublisherWorker, _Worker("publisher")),
        logger=cast(LoggerPort, _LoggerStub()),
    )

    assert await use_case.start_background() is True
    await asyncio.wait_for(setup_completed.wait(), timeout=1)

    await asyncio.wait_for(use_case.stop_background(), timeout=1)

    assert use_case.status() == "stopped"
    assert use_case.power_status() is SwitchPowerState.STOPPED
    assert events == [
        "session_setup",
        "capture_setup",
        "publisher_start",
        "capture_interval_1.0",
        "capture_start",
        "cancel",
        "capture_stop",
        "publisher_stop",
        "capture_teardown",
        "session_teardown",
    ]
