"""macOS の起動競合を検出し、確認された対象だけを停止する。"""

from __future__ import annotations

import os
import importlib
import socket
import stat
import threading
import time
from pathlib import Path
from typing import Callable, Protocol, TextIO, cast

import psutil


class _Application(Protocol):
    def activateIgnoringOtherApps_(self, active: bool) -> None: ...

    def terminate(self) -> bool: ...


class _ApplicationClass(Protocol):
    def sharedApplication(self) -> _Application: ...

    def runningApplicationWithProcessIdentifier_(
        self, pid: int
    ) -> _Application | None: ...


class _Alert(Protocol):
    def init(self) -> _Alert: ...

    def setMessageText_(self, message: str) -> None: ...

    def setInformativeText_(self, message: str) -> None: ...

    def addButtonWithTitle_(self, title: str) -> None: ...

    def runModal(self) -> int: ...


class _AlertClass(Protocol):
    def alloc(self) -> _Alert: ...


class _AppKit(Protocol):
    NSApplication: _ApplicationClass
    NSRunningApplication: _ApplicationClass
    NSAlert: _AlertClass
    NSAlertFirstButtonReturn: int


class StartupLock:
    """同時に起動するインスタンスの競合確認を直列化する。"""

    def __init__(self) -> None:
        import fcntl

        path = Path("/tmp") / f"splat-replay-start-{os.getuid()}.lock"
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or not stat.S_ISREG(info.st_mode):
            os.close(fd)
            raise PermissionError("起動ロックの所有者を確認できません")
        self.file: TextIO = os.fdopen(fd, "a+")
        self._guard = threading.Lock()
        try:
            fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            self.file.close()
            raise

    def close(self) -> None:
        import fcntl

        with self._guard:
            if not self.file.closed:
                fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
                self.file.close()


def _port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("0.0.0.0", port))
        except OSError:
            return True
    return False


def _find_backend(port: int, executable: Path) -> psutil.Process | None:
    """同じユーザーと実行ファイルの待受プロセスだけを返す。"""
    for proc in psutil.process_iter():
        try:
            if proc.uids().real != os.getuid():
                continue
            if Path(proc.exe()).resolve() != executable.resolve():
                continue
            if not any(
                "--multiprocessing-fork" in arg for arg in proc.cmdline()
            ):
                continue
            if any(
                conn.status == psutil.CONN_LISTEN and conn.laddr.port == port
                for conn in proc.net_connections(kind="tcp")
            ):
                return proc
        except (psutil.Error, OSError):
            continue
    return None


def _parent(
    backend: psutil.Process, executable: Path
) -> psutil.Process | None:
    try:
        parent = backend.parent()
        if (
            parent is not None
            and parent.uids().real == os.getuid()
            and Path(parent.exe()).resolve() == executable.resolve()
            and not any(
                "--multiprocessing-fork" in arg for arg in parent.cmdline()
            )
        ):
            return parent
    except (psutil.Error, OSError):
        pass
    return None


def _alert(title: str, message: str, buttons: tuple[str, ...]) -> int:
    appkit = cast(_AppKit, importlib.import_module("AppKit"))

    app = appkit.NSApplication.sharedApplication()
    app.activateIgnoringOtherApps_(True)
    alert = appkit.NSAlert.alloc().init()
    alert.setMessageText_(title)
    alert.setInformativeText_(message)
    for button in buttons:
        alert.addButtonWithTitle_(button)
    return int(alert.runModal()) - int(appkit.NSAlertFirstButtonReturn)


def _request_normal_quit(parent: psutil.Process) -> bool:
    appkit = cast(_AppKit, importlib.import_module("AppKit"))

    app = appkit.NSRunningApplication.runningApplicationWithProcessIdentifier_(
        parent.pid
    )
    return bool(app is not None and parent.is_running() and app.terminate())


def _wait_for_stop(
    port: int,
    backend: psutil.Process,
    parent: psutil.Process | None,
    timeout: float,
) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        alive = False
        for proc in (backend, parent):
            try:
                if (
                    proc is not None
                    and proc.is_running()
                    and proc.status() != psutil.STATUS_ZOMBIE
                ):
                    alive = True
            except psutil.NoSuchProcess:
                continue
            except (psutil.Error, OSError):
                alive = True
        if not alive and not _port_in_use(port):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)


def prepare_startup(
    port: int,
    executable: Path,
    *,
    alert: Callable[[str, str, tuple[str, ...]], int] = _alert,
    request_quit: Callable[[psutil.Process], bool] = _request_normal_quit,
) -> bool:
    """競合する旧アプリの停止に同意した場合のみ起動を許可する。"""
    if not _port_in_use(port):
        return True
    backend = _find_backend(port, executable)
    if backend is None:
        alert(
            "起動できません",
            f"ポート {port} を使用中のアプリを確認できません。",
            ("終了",),
        )
        return False
    if (
        alert(
            "Splat Replay はすでに動作しています",
            "前の Splat Replay を停止してから起動しますか？",
            ("停止して起動", "起動を中止"),
        )
        != 0
    ):
        return False

    parent = _parent(backend, executable)
    try:
        requested = parent is not None and request_quit(parent)
    except (psutil.Error, OSError):
        requested = False
    if requested and _wait_for_stop(port, backend, parent, 1):
        return True
    if _wait_for_stop(port, backend, parent, 0):
        return True
    while requested:
        choice = alert(
            "前のアプリの終了を待っています",
            "録画や編集が完了するまで待ちます。起動を中止しても、前のアプリの終了処理は続きます。",
            ("終了を待つ", "起動を中止"),
        )
        if choice != 0:
            return False
        if _wait_for_stop(port, backend, parent, 5):
            return True
    if (
        alert(
            "前のアプリを強制終了しますか？",
            "通常の終了を要求できませんでした。強制終了すると、録画中・編集中のデータが失われる可能性があります。",
            ("起動を中止", "強制終了して起動"),
        )
        != 1
    ):
        return False

    current = _find_backend(port, executable)
    if _port_in_use(port) and current != backend:
        alert(
            "起動できません",
            "停止対象が変わったため、起動を中止しました。",
            ("終了",),
        )
        return False
    try:
        # Process は生成時刻も照合するため、PID 再利用時は別プロセスを終了しない。
        for proc in (parent, backend):
            if proc is not None:
                try:
                    if proc.is_running():
                        proc.kill()
                except psutil.NoSuchProcess:
                    continue
    except (psutil.Error, OSError):
        alert(
            "起動できません", "前のアプリを停止できませんでした。", ("終了",)
        )
        return False
    if not _wait_for_stop(port, backend, parent, 10):
        alert(
            "起動できません",
            "前のアプリの停止を確認できませんでした。",
            ("終了",),
        )
        return False
    return True
