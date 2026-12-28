"""Webview desktop application entrypoint."""

from __future__ import annotations

import multiprocessing
import os
import sys
import traceback
import argparse
from pathlib import Path

# PyInstaller の windowed モードでは標準出力が存在しない。
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

# Finder から起動した frozen app では Homebrew のツールを優先する。
if sys.platform == "darwin" and getattr(sys, "frozen", False):
    homebrew_bin = "/opt/homebrew/bin"
    path_entries = [
        entry
        for entry in os.environ.get("PATH", "").split(os.pathsep)
        if entry and entry != homebrew_bin
    ]
    os.environ["PATH"] = os.pathsep.join([homebrew_bin, *path_entries])

# frozen worker が GUI などの重い import を実行する前に分岐させる。
if __name__ == "__main__" and (
    sys.platform == "win32" or getattr(sys, "frozen", False)
):
    multiprocessing.freeze_support()

# 演出の作業プロセス。画面は出さず、1試合分の書き出しだけをして終わる。
if __name__ == "__main__" and "--decoration-worker" in sys.argv[1:2]:
    from splat_replay.infrastructure.adapters.decoration import worker

    raise SystemExit(worker.main(sys.argv[2:]))

from splat_replay.infrastructure.config import load_settings_from_toml
from splat_replay.infrastructure.filesystem import (
    ASSETS_DIR,
    PROJECT_ROOT,
)
from splat_replay.infrastructure.logging import get_logger
from splat_replay.interface.gui.webview_app import (
    SplatReplayWebViewApp,
    resolve_backend_hosts,
)


def main() -> None:
    """Entry point for the WebView desktop app."""
    logger = get_logger()
    parser = argparse.ArgumentParser(description="SplatReplay デスクトップ")
    parser.add_argument("--background", action="store_true")
    parser.add_argument("--hold", action="store_true")
    parser.add_argument(
        "--desktop-command",
        choices=("show", "update", "cancel", "quit", "resume", "status"),
    )
    args = parser.parse_args()
    instance = None
    startup_lock = None
    if sys.platform == "win32":
        from splat_replay.infrastructure.adapters.system.desktop_instance import (
            DesktopInstance,
        )

        identity = (
            Path(sys.executable)
            if getattr(sys, "frozen", False)
            else PROJECT_ROOT / "SplatReplay.exe"
        )
        instance = DesktopInstance(
            identity, client_only=args.desktop_command is not None
        )
        if args.desktop_command is not None or not instance.owner:
            try:
                if args.desktop_command == "status":
                    code = instance.status()
                elif instance.owner:
                    code = 4
                else:
                    code = (
                        0
                        if instance.send(args.desktop_command or "show")
                        else 3
                    )
            finally:
                instance.close()
            raise SystemExit(code)
        if instance.updating() and not args.hold:
            instance.close()
            logger.info(
                "アプリを更新しています。完了後にもう一度開いてください"
            )
            raise SystemExit(8)

    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        from splat_replay.interface.gui.macos_startup import (
            StartupLock,
            _alert,
            prepare_startup,
        )

        try:
            startup_lock = StartupLock()
        except OSError:
            _alert(
                "起動できません",
                "別の Splat Replay が起動処理中です。",
                ("終了",),
            )
            raise SystemExit(1) from None
        if not prepare_startup(8000, Path(sys.executable)):
            startup_lock.close()
            raise SystemExit(1)

    try:
        logger.info("=== Splat Replay WebView App Starting ===")
        logger.info(f"Python executable: {sys.executable}")
        logger.info(f"Frozen: {getattr(sys, 'frozen', False)}")
        logger.info(f"PROJECT_ROOT: {PROJECT_ROOT}")

        settings = load_settings_from_toml()
        backend_bind_host, backend_url_host = resolve_backend_hosts(
            settings.remote_access.enabled
        )
        app_instance = SplatReplayWebViewApp(
            project_root=PROJECT_ROOT,
            startup_video=ASSETS_DIR / "startup-loading.mp4",
            logger=logger,
            backend_app_module="splat_replay.bootstrap.web_app:app",
            render_mode=settings.webview.render_mode,
            backend_bind_host=backend_bind_host,
            backend_url_host=backend_url_host,
            desktop_control=instance,
            background=args.background,
            hold=args.hold,
            startup_complete=startup_lock.close if startup_lock else None,
        )
        app_instance.run()

    except Exception as e:
        logger.error("Fatal error occurred", error=str(e), exc_info=True)
        print(f"\n{'=' * 60}")
        print("FATAL ERROR:")
        print(f"{'=' * 60}")
        print(f"{type(e).__name__}: {e}")
        print(f"\n{'=' * 60}")
        print("Traceback:")
        print(f"{'=' * 60}")
        traceback.print_exc()
        print(f"{'=' * 60}\n")
        raise
    finally:
        if startup_lock is not None:
            startup_lock.close()
        if instance is not None:
            instance.close()


__all__ = ["main"]


if __name__ == "__main__":
    main()
