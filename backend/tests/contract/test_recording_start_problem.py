"""録画開始結果の表示境界を確認する。"""

import pytest
from fastapi.testclient import TestClient

from splat_replay.application.services.recording.auto_recorder import (
    AutoRecorder,
)
from splat_replay.domain.events.recording_events import RecordingStartProblem
from splat_replay.infrastructure.adapters.messaging.event_bus_adapter import (
    EventBusPortAdapter,
)
from splat_replay.infrastructure.messaging import EventBus

pytestmark = pytest.mark.contract


def test_unknown_recording_state_is_returned_by_api(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(AutoRecorder, "get_state", lambda self: "UNKNOWN")
    response = client.get("/api/recorder/state")
    assert response.status_code == 200
    assert response.json() == {"state": "UNKNOWN"}


@pytest.mark.parametrize("status", ["failed", "unknown"])
def test_start_problem_event_contains_status(status: str) -> None:
    bus = EventBus()
    subscription = bus.subscribe()
    EventBusPortAdapter(bus).publish_domain_event(
        RecordingStartProblem(status=status)
    )
    events = subscription.poll()
    assert len(events) == 1
    assert events[0].type == "domain.recording.start_problem"
    assert events[0].payload["status"] == status
