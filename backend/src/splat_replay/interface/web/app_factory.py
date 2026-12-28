"""FastAPI application factory and route definitions."""

from __future__ import annotations

import contextlib
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from splat_replay.application.interfaces import DesktopNotificationPort
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response, JSONResponse
from splat_replay.application.services.system.desktop_maintenance import (
    DesktopMaintenance,
)
from splat_replay.interface.gui.desktop_control import (
    DesktopSignals,
    describe_tray_status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from splat_replay.interface.web.routers import (
    create_assets_router,
    create_decoration_router,
    create_events_router,
    create_file_serving_router,
    create_history_router,
    create_imported_videos_router,
    create_legal_documents_router,
    create_metadata_router,
    create_notifications_router,
    create_process_router,
    create_recording_router,
    create_remote_access_router,
    create_settings_router,
    create_setup_router,
)
from splat_replay.interface.web.server import WebAPIServer


FRONTEND_ENTRY_HEADERS: dict[str, str] = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
}


def _frontend_file_response(file_path: str | Path) -> FileResponse:
    path = Path(file_path)
    if path.name == "index.html":
        return FileResponse(path, headers=FRONTEND_ENTRY_HEADERS)
    return FileResponse(path)


def create_app(
    server: WebAPIServer,
    enable_lifespan: bool = True,
    macos_notification_sender: DesktopNotificationPort | None = None,
) -> FastAPI:
    """FastAPIアプリケーションを作成する。

    Args:
        server: WebAPIServerインスタンス
        enable_lifespan: lifespan イベントを有効化するか（テスト時は False）

    Returns:
        FastAPIアプリケーション
    """
    setup_service = server.setup_service
    system_check_service = server.system_check_service
    system_setup_service = server.system_setup_service
    error_handler = server.error_handler
    logger = server.logger
    device_checker = server.device_checker
    recording_preparation_service = server.recording_preparation_service
    upload_use_case = server.upload_use_case
    active_mutations = 0
    maintenance: DesktopMaintenance | None = None
    signals: DesktopSignals | None = None

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        nonlocal maintenance, signals
        # Startup
        import asyncio

        signals = getattr(_app.state, "desktop_signals", None)
        await server.imported_video_service.resume_pending()
        auto_recording_use_case = server.auto_recording_use_case_factory()
        if signals is not None:
            maintenance = DesktopMaintenance(
                auto_recording_use_case,
                server.auto_process_service,
                signals.requested.is_set,
                signals.ready.set,
                lambda: active_mutations == 0
                and server.auto_recorder.get_state() == "STOPPED",
                quitting=signals.quitting.is_set,
            )
            auto_recording_use_case.maintenance_check = maintenance.check

        async def wait_for_activation() -> None:
            if signals is not None:
                while not signals.activated.is_set():
                    await asyncio.sleep(0.1)

        async def run_auto_recording() -> None:
            await wait_for_activation()
            setup_status_error_logged = False
            while True:
                try:
                    setup_completed = await asyncio.to_thread(
                        setup_service.is_installation_completed
                    )
                except Exception as exc:  # noqa: BLE001
                    if not setup_status_error_logged:
                        logger.error(
                            "自動録画開始前のセットアップ状態確認に失敗しました",
                            error=str(exc),
                        )
                        setup_status_error_logged = True
                else:
                    setup_status_error_logged = False
                    if setup_completed:
                        break
                await asyncio.sleep(1)
            await auto_recording_use_case.start_background()

        async def run_auto_process() -> None:
            await wait_for_activation()
            await server.auto_process_service.start()

        auto_recording_task = asyncio.create_task(run_auto_recording())
        auto_process_task = asyncio.create_task(run_auto_process())

        async def check_stopped_worker() -> None:
            # 稼働中は録画ループが所有し、初回起動待機中と停止後に判定する。
            while True:
                if signals is not None:
                    icon, text = describe_tray_status(
                        server.auto_recorder.get_state(),
                        server.start_edit_upload_uc.get_state(),
                        auto_recording_use_case.status(),
                        auto_recording_use_case.power_status().value,
                    )
                    signals.tray_status.value = f"{icon}|{text}".encode(
                        "utf-8"
                    )
                recording_status = auto_recording_use_case.status()
                if maintenance is not None and (
                    recording_status == "stopped"
                    or (
                        recording_status == "idle"
                        and signals is not None
                        and signals.activated.is_set()
                    )
                ):
                    maintenance.check()
                await asyncio.sleep(0.1)

        maintenance_task = (
            asyncio.create_task(check_stopped_worker())
            if signals is not None
            else None
        )
        if signals is not None:
            signals.started.set()
        try:
            yield
        finally:
            # Shutdown
            try:
                if maintenance_task is not None:
                    maintenance_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await maintenance_task
                auto_recording_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await auto_recording_task
                await auto_recording_use_case.stop_background()
                auto_process_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await auto_process_task
                auto_recording_use_case.maintenance_check = None
                await server.imported_video_service.shutdown()
            finally:
                await server.video_preview_service.close()

    # テスト時は lifespan を無効化
    if enable_lifespan:
        app = FastAPI(title="Splat Replay Web API", lifespan=lifespan)
    else:
        app = FastAPI(title="Splat Replay Web API")

    @app.middleware("http")
    async def guard_maintenance(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        nonlocal active_mutations
        if request.method in {"GET", "HEAD", "OPTIONS"}:
            return await call_next(request)
        if (maintenance is not None and maintenance.entered) or (
            signals is not None and not signals.activated.is_set()
        ):
            return JSONResponse(
                {"detail": "更新準備中です。しばらくお待ちください。"},
                status_code=503,
            )
        active_mutations += 1
        try:
            return await call_next(request)
        finally:
            active_mutations -= 1

    # CORS設定 (開発時 & pywebview)
    # pywebview からのアクセスも許可するため、127.0.0.1:8000 と localhost:8000 を追加
    # type: ignore[arg-type] - FastAPIのadd_middlewareとStarletteのCORSMiddlewareの型定義の不一致
    app.add_middleware(
        CORSMiddleware,  # type: ignore[arg-type]
        allow_origins=[
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:8000",
            "http://127.0.0.1:8000",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 静的ファイル配信 (フロントエンド)
    frontend_dist = server.project_root / "frontend" / "dist"
    frontend_exists = frontend_dist.is_dir()
    frontend_assets_dir = frontend_dist / "assets"

    if frontend_exists:
        # 静的ファイルをマウント (APIルート以外)
        if frontend_assets_dir.is_dir():
            app.mount(
                "/assets",
                StaticFiles(directory=str(frontend_assets_dir)),
                name="assets",
            )

    # ヘルスチェックエンドポイント (常に有効)
    @app.get("/api/health")
    async def health() -> dict[str, str]:
        """ヘルスチェックエンドポイント"""
        return {"status": "ok"}

    # セットアップルーターを登録
    setup_router = create_setup_router(
        setup_service=setup_service,
        system_check_service=system_check_service,
        system_setup_service=system_setup_service,
        error_handler=error_handler,
        logger=logger,
        device_checker=device_checker,
        recording_preparation_service=recording_preparation_service,
        auto_uploader=upload_use_case.uploader,
    )
    app.include_router(setup_router)

    # 各機能ルーターを登録
    events_router = create_events_router(server)
    app.include_router(events_router)

    app.include_router(create_decoration_router(server))

    recording_router = create_recording_router(server)
    app.include_router(recording_router)

    assets_router = create_assets_router(server)
    app.include_router(assets_router)

    # ファイル配信ルーター（静的リソース配信、/apiプレフィックス無し）
    file_serving_router = create_file_serving_router(server)
    app.include_router(file_serving_router)

    # 通知ルーターを登録
    notifications_router = create_notifications_router(
        server.assets_dir, macos_notification_sender
    )
    app.include_router(notifications_router)

    metadata_router = create_metadata_router(server)
    app.include_router(metadata_router)

    settings_router = create_settings_router(server)
    app.include_router(settings_router)
    if server.thumbnail_design_service is not None:
        from splat_replay.interface.web.routers.thumbnail_design import (
            create_thumbnail_design_router,
        )

        app.include_router(
            create_thumbnail_design_router(server.thumbnail_design_service)
        )

    remote_access_router = create_remote_access_router(server)
    app.include_router(remote_access_router)

    process_router = create_process_router(server)
    app.include_router(process_router)

    history_router = create_history_router(server)
    app.include_router(history_router)

    app.include_router(
        create_imported_videos_router(server.imported_video_service)
    )
    if server.editing_projects_service is not None:
        from splat_replay.interface.web.routers.editing_projects import (
            create_editing_projects_router,
        )

        app.include_router(
            create_editing_projects_router(server.editing_projects_service)
        )
    app.include_router(create_legal_documents_router(server.project_root))

    # === SPA用 Catch-all ルート (最後に定義してAPIルートより優先度を下げる) ===
    if frontend_exists:

        @app.get("/{full_path:path}")
        async def serve_frontend(full_path: str) -> FileResponse:
            """SPAフロントエンド配信 (APIパス以外)"""
            # APIパスは既に上記で定義済みなので、ここには来ない
            # ただし念のため明示的に除外
            if full_path.startswith("api/"):
                raise HTTPException(
                    status_code=404, detail="API endpoint not found"
                )

            # セキュリティ: パストラバーサル・不正パス検出
            # 1. ..を含むパス
            # 2. 絶対パスの開始
            # 3. システムディレクトリの疑い（etc, usr, var, sys, proc等）
            suspicious_patterns = [
                "etc/",
                "usr/",
                "var/",
                "sys/",
                "proc/",
                "root/",
                "home/",
            ]
            if (
                ".." in full_path
                or full_path.startswith("/")
                or any(
                    full_path.startswith(pattern)
                    for pattern in suspicious_patterns
                )
            ):
                raise HTTPException(status_code=400, detail="Invalid path")

            # ファイルが存在する場合はそれを返す
            file_path = frontend_dist / full_path
            if file_path.is_file():
                return _frontend_file_response(file_path)

            # それ以外はindex.htmlを返す (SPAルーティング)
            return _frontend_file_response(frontend_dist / "index.html")

    return app


__all__ = ["create_app"]
__all__ = ["create_app"]
