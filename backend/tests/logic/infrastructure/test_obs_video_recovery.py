from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import cast

import pytest
from structlog.stdlib import BoundLogger

from splat_replay.domain.config import OBSSettings
from splat_replay.domain.exceptions import DeviceError
from splat_replay.application.interfaces.recording import (
    RecordingStartFailed,
    RecordingStartUnconfirmed,
)
from splat_replay.infrastructure.adapters.obs.recorder_controller import (
    OBSRecorderController,
)
from splat_replay.infrastructure.adapters.obs.websocket_client import (
    OBSWebSocketClient,
)
from splat_replay.infrastructure.adapters.obs.process_manager import (
    OBSProcessManager,
)


def _response(data: dict[str, object]) -> SimpleNamespace:
    return SimpleNamespace(
        res_data=data, req_status={"code": 100, "result": True}
    )


class _WebSocket:
    is_connected = True

    def __init__(self) -> None:
        self.active_output: str | None = None
        self.unknown_output = False
        self.kind = "macos-avcapture"
        self.ambiguous = False
        self.visible = True
        self.selected_device = "capture-id"
        self.properties_available = True
        self.fail_clear = False
        self.reject_clear = False
        self.hold_clear = False
        self.change_during_inspection: str | None = None
        self.output_error: tuple[str, int] | None = None
        self.clear_entered = asyncio.Event()
        self.settings: list[dict[str, object]] = []

    async def request(
        self,
        request_type: str,
        *,
        idempotent: bool,
        request_data: dict[str, object] | None = None,
    ) -> SimpleNamespace:
        data = request_data or {}
        if (
            self.output_error is not None
            and request_type == self.output_error[0]
        ):
            return SimpleNamespace(
                res_data=None,
                req_status={"code": self.output_error[1], "result": False},
            )
        if request_type in {
            "GetRecordStatus",
            "GetStreamStatus",
            "GetReplayBufferStatus",
        }:
            return _response(
                {}
                if self.unknown_output
                else {"outputActive": request_type == self.active_output}
            )
        if request_type == "GetCurrentProgramScene":
            return _response({"currentProgramSceneName": "scene"})
        if request_type == "GetSceneItemList":
            return _response(
                {
                    "sceneItems": [
                        {
                            "sourceName": "video",
                            "sceneItemEnabled": self.visible,
                            "isGroup": False,
                        }
                    ]
                }
            )
        if request_type == "GetInputList":
            return _response(
                {"inputs": [{"inputName": "video", "inputKind": self.kind}]}
            )
        if request_type == "GetInputSettings":
            return _response(
                {
                    "inputSettings": {
                        "device": self.selected_device,
                        "preset": "unchanged",
                    }
                }
            )
        if request_type == "GetInputPropertiesListPropertyItems":
            items = [
                {
                    "itemName": "Capture",
                    "itemValue": "capture-id",
                    "itemEnabled": True,
                }
            ]
            if self.ambiguous:
                items *= 2
            if self.change_during_inspection == "output":
                self.active_output = "GetRecordStatus"
            if self.change_during_inspection == "device":
                self.selected_device = "manual-selection"
            return _response(
                {"propertyItems": items} if self.properties_available else {}
            )
        if request_type == "GetSourceActive":
            return _response({"videoActive": True})
        if request_type == "SetInputSettings":
            self.settings.append(data)
            if data["inputSettings"] == {"device": ""}:
                self.clear_entered.set()
                if self.fail_clear:
                    raise RuntimeError("response lost")
                if self.reject_clear:
                    return SimpleNamespace(
                        res_data=None,
                        req_status={"code": 700, "result": False},
                    )
                if self.hold_clear:
                    await asyncio.Event().wait()
            return _response({})
        raise AssertionError(request_type)


def _controller(ws: _WebSocket) -> OBSRecorderController:
    logger = SimpleNamespace(
        info=lambda *a, **kw: None, warning=lambda *a, **kw: None
    )
    controller = OBSRecorderController(
        OBSSettings(), cast(BoundLogger, logger)
    )

    async def is_running() -> bool:
        return True

    controller._process_manager = cast(
        OBSProcessManager, SimpleNamespace(is_running=is_running)
    )
    controller._ws_client = cast(OBSWebSocketClient, ws)
    return controller


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["active", "inactive", "unknown"])
async def test_recording_start_checks_actual_obs_status(outcome: str) -> None:
    class StartWebSocket(_WebSocket):
        def __init__(self) -> None:
            super().__init__()
            self.started = False

        async def request(
            self,
            request_type: str,
            idempotent: bool = False,
            request_data: dict[str, object] | None = None,
        ) -> SimpleNamespace:
            if request_type == "StartRecord":
                self.started = True
                return _response({})
            if request_type == "GetRecordStatus":
                if self.started and outcome == "unknown":
                    return _response({})
                return _response(
                    {
                        "outputActive": self.started and outcome == "active",
                        "outputPaused": False,
                    }
                )
            return await super().request(
                request_type, idempotent=idempotent, request_data=request_data
            )

    controller = _controller(StartWebSocket())
    if outcome == "active":
        await controller.start()
    else:
        error = (
            RecordingStartFailed
            if outcome == "inactive"
            else RecordingStartUnconfirmed
        )
        with pytest.raises(error):
            await controller.start()


@pytest.mark.asyncio
async def test_unknown_initial_recording_status_does_not_start_recording() -> (
    None
):
    class UnknownWebSocket(_WebSocket):
        async def request(
            self,
            request_type: str,
            idempotent: bool = False,
            request_data: dict[str, object] | None = None,
        ) -> SimpleNamespace:
            if request_type == "GetRecordStatus":
                return _response({})
            raise AssertionError(f"unexpected request: {request_type}")

    with pytest.raises(RecordingStartUnconfirmed):
        await _controller(UnknownWebSocket()).start()


@pytest.mark.asyncio
async def test_reselects_only_device_and_keeps_other_settings() -> None:
    ws = _WebSocket()
    assert await _controller(ws).reselect_video_input("Capture")
    assert ws.settings == [
        {
            "inputName": "video",
            "inputSettings": {"device": ""},
            "overlay": True,
        },
        {
            "inputName": "video",
            "inputSettings": {"device": "capture-id"},
            "overlay": True,
        },
    ]


@pytest.mark.asyncio
async def test_disabled_replay_buffer_does_not_block_video_recovery() -> None:
    ws = _WebSocket()
    # 実OBSの無効なリプレイバッファは、停止boolではなく604で応答する。
    ws.output_error = ("GetReplayBufferStatus", 604)
    assert await _controller(ws).reselect_video_input("Capture")
    assert ws.settings[-1]["inputSettings"] == {"device": "capture-id"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "output,code",
    [
        ("GetRecordStatus", 604),
        ("GetStreamStatus", 604),
        ("GetReplayBufferStatus", 600),
        ("GetReplayBufferStatus", 700),
    ],
)
async def test_other_output_errors_still_prevent_recovery(
    output: str, code: int
) -> None:
    ws = _WebSocket()
    ws.output_error = (output, code)
    assert not await _controller(ws).reselect_video_input("Capture")
    assert ws.settings == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reason",
    [
        "GetRecordStatus",
        "GetStreamStatus",
        "GetReplayBufferStatus",
        "unknown",
        "ambiguous",
        "hidden",
        "other_device",
        "unavailable",
        "unsupported",
    ],
)
async def test_never_mutates_output_or_ambiguous_input(reason: str) -> None:
    ws = _WebSocket()
    if reason.startswith("Get"):
        ws.active_output = reason
    ws.unknown_output = reason == "unknown"
    ws.ambiguous = reason == "ambiguous"
    ws.visible = reason != "hidden"
    ws.properties_available = reason != "unavailable"
    if reason == "other_device":
        ws.selected_device = "other-id"
    if reason == "unsupported":
        ws.kind = "dshow_input"
    assert not await _controller(ws).reselect_video_input("Capture")
    assert ws.settings == []


@pytest.mark.asyncio
async def test_restores_original_device_after_clear_response_failure() -> None:
    ws = _WebSocket()
    ws.fail_clear = True
    with pytest.raises(RuntimeError, match="response lost"):
        await _controller(ws).reselect_video_input("Capture")
    assert ws.settings[-1]["inputSettings"] == {"device": "capture-id"}


@pytest.mark.asyncio
async def test_rejected_reselection_is_not_reported_as_success_and_restores_device() -> (
    None
):
    ws = _WebSocket()
    ws.reject_clear = True
    with pytest.raises(DeviceError):
        await _controller(ws).reselect_video_input("Capture")
    assert ws.settings[-1]["inputSettings"] == {"device": "capture-id"}


@pytest.mark.asyncio
async def test_cancellation_restores_device_before_releasing_operation_lock() -> (
    None
):
    ws = _WebSocket()
    ws.hold_clear = True
    controller = _controller(ws)
    task = asyncio.create_task(controller.reselect_video_input("Capture"))
    await asyncio.wait_for(ws.clear_entered.wait(), timeout=1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert ws.settings[-1]["inputSettings"] == {"device": "capture-id"}
    assert not controller._operation_lock.locked()


@pytest.mark.asyncio
async def test_recovery_waits_for_existing_recorder_operation() -> None:
    ws = _WebSocket()
    controller = _controller(ws)
    async with controller._operation_guard():
        task = asyncio.create_task(controller.reselect_video_input("Capture"))
        await asyncio.sleep(0)
        assert not task.done()
        assert ws.settings == []
    assert await task


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["output", "device"])
async def test_manual_change_during_inspection_cancels_recovery(
    change: str,
) -> None:
    ws = _WebSocket()
    ws.change_during_inspection = change
    assert not await _controller(ws).reselect_video_input("Capture")
    assert ws.settings == []


@pytest.mark.asyncio
async def test_start_requested_while_waiting_for_obs_lock_prevents_recovery() -> (
    None
):
    ws = _WebSocket()
    controller = _controller(ws)
    allowed = True
    async with controller._operation_guard():
        task = asyncio.create_task(
            controller.reselect_video_input(
                "Capture",
                can_recover=lambda: allowed,
            )
        )
        await asyncio.sleep(0)
        allowed = False
    assert not await task
    assert ws.settings == []
