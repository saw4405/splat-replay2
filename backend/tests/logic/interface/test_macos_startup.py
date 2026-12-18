from __future__ import annotations

from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import psutil
import pytest

from splat_replay.interface.gui import macos_startup


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS の起動排他")
def test_simultaneous_startups_are_serialized(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(macos_startup, "Path", lambda path: tmp_path)
    first = macos_startup.StartupLock()
    try:
        with pytest.raises(BlockingIOError):
            macos_startup.StartupLock()
    finally:
        first.close()
    second = macos_startup.StartupLock()
    second.close()


@pytest.mark.parametrize("choice", [0, 1])
def test_orphan_requires_separate_force_confirmation(
    monkeypatch: pytest.MonkeyPatch, choice: int
) -> None:
    backend = Mock()
    backend.is_running.return_value = True
    alerts = Mock(side_effect=[0, choice])
    monkeypatch.setattr(macos_startup, "_port_in_use", lambda port: True)
    monkeypatch.setattr(
        macos_startup, "_find_backend", lambda port, exe: backend
    )
    monkeypatch.setattr(macos_startup, "_parent", lambda proc, exe: None)
    monkeypatch.setattr(
        macos_startup, "_wait_for_stop", Mock(side_effect=[False, True])
    )

    result = macos_startup.prepare_startup(8000, Path("/app"), alert=alerts)

    assert result is (choice == 1)
    if choice == 1:
        backend.kill.assert_called_once()
    else:
        backend.kill.assert_not_called()
    assert "データが失われる可能性" in alerts.call_args_list[1].args[1]


def test_cancel_and_unidentified_port_do_not_stop_anything(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = Mock()
    monkeypatch.setattr(macos_startup, "_port_in_use", lambda port: True)
    monkeypatch.setattr(
        macos_startup, "_find_backend", lambda port, exe: backend
    )
    assert not macos_startup.prepare_startup(
        8000, Path("/app"), alert=Mock(return_value=1)
    )
    backend.kill.assert_not_called()
    monkeypatch.setattr(macos_startup, "_find_backend", lambda port, exe: None)
    assert not macos_startup.prepare_startup(
        8000, Path("/app"), alert=Mock(return_value=0)
    )
    backend.kill.assert_not_called()


def test_normal_quit_waits_for_old_app_before_starting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend, parent = Mock(), Mock()
    alert = Mock(return_value=0)
    request_quit = Mock(return_value=True)
    monkeypatch.setattr(macos_startup, "_port_in_use", lambda port: True)
    monkeypatch.setattr(
        macos_startup, "_find_backend", lambda port, exe: backend
    )
    monkeypatch.setattr(macos_startup, "_parent", lambda proc, exe: parent)
    monkeypatch.setattr(
        macos_startup, "_wait_for_stop", Mock(return_value=True)
    )

    assert macos_startup.prepare_startup(
        8000, Path("/app"), alert=alert, request_quit=request_quit
    )
    request_quit.assert_called_once_with(parent)
    backend.kill.assert_not_called()
    parent.kill.assert_not_called()
    assert alert.call_count == 1


def test_user_can_keep_waiting_for_normal_quit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend, parent = Mock(), Mock()
    wait = Mock(side_effect=[False, False, True])
    monkeypatch.setattr(macos_startup, "_port_in_use", lambda port: True)
    monkeypatch.setattr(
        macos_startup, "_find_backend", lambda port, exe: backend
    )
    monkeypatch.setattr(macos_startup, "_parent", lambda proc, exe: parent)
    monkeypatch.setattr(macos_startup, "_wait_for_stop", wait)
    assert macos_startup.prepare_startup(
        8000,
        Path("/app"),
        alert=Mock(side_effect=[0, 0]),
        request_quit=Mock(return_value=True),
    )
    backend.kill.assert_not_called()
    parent.kill.assert_not_called()


def test_changed_port_owner_is_never_killed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend, replacement = Mock(), Mock()
    monkeypatch.setattr(macos_startup, "_port_in_use", lambda port: True)
    monkeypatch.setattr(
        macos_startup,
        "_find_backend",
        Mock(side_effect=[backend, replacement]),
    )
    monkeypatch.setattr(macos_startup, "_parent", lambda proc, exe: None)
    monkeypatch.setattr(
        macos_startup, "_wait_for_stop", Mock(return_value=False)
    )
    assert not macos_startup.prepare_startup(
        8000, Path("/app"), alert=Mock(side_effect=[0, 1, 0])
    )
    backend.kill.assert_not_called()
    replacement.kill.assert_not_called()


@pytest.mark.skipif(
    sys.platform != "darwin", reason="macOS 固有のプロセス識別"
)
def test_force_confirmation_stops_only_real_listening_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code = (
        "import socket, time; "
        "s=socket.socket(); s.bind(('127.0.0.1', 0)); s.listen(); "
        "print(s.getsockname()[1], flush=True); time.sleep(60)"
    )
    child = subprocess.Popen(
        [sys.executable, "-c", code, "--multiprocessing-fork"],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None
        port = int(child.stdout.readline())
        executable = Path(psutil.Process(child.pid).exe())
        monkeypatch.setattr(macos_startup, "_parent", lambda proc, exe: None)

        assert not macos_startup.prepare_startup(
            port, executable, alert=Mock(side_effect=[0, 0])
        )
        assert child.poll() is None
        assert macos_startup.prepare_startup(
            port, executable, alert=Mock(side_effect=[0, 1])
        )
        assert child.wait(timeout=3) != 0
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=3)
        if child.stdout is not None:
            child.stdout.close()
