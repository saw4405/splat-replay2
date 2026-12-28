"""Web application composition root."""

from __future__ import annotations

from pathlib import Path

import sys
from typing import Any, AsyncGenerator, Dict, Literal

from splat_replay.application.interfaces.thumbnail_design import (
    ThumbnailAssetsPort,
)
from splat_replay.application.services.editing.decoration_board import (
    DecorationBoard,
)
from splat_replay.application.services.editing.thumbnail_design_service import (
    ThumbnailDesignService,
)
from splat_replay.application.services.editing.thumbnail_generator import (
    ThumbnailGenerator,
)

import punq
from fastapi import FastAPI
from splat_replay.application.interfaces import (
    ConfigPort,
    FileSystemPort,
    ImageSelector,
    PathsPort,
    SubtitleEditorPort,
    TextToSpeechPort,
    ThumbnailRuleImageResolverPort,
    DesktopNotificationPort,
    EventBusPort,
    FramePreviewPort,
    ImportedVideoProbePort,
    LoggerPort,
    VideoEditorPort,
)
from splat_replay.application.interfaces.imported_video import (
    ImportedVideoWeaponRecognitionFactoryPort,
)
from splat_replay.application.services import (
    AutoRecorder,
    DeviceChecker,
    ErrorHandler,
    ProgressEventStore,
    RecordingPreparationService,
    SetupService,
    SystemCheckService,
    SystemSetupService,
)
from splat_replay.application.services.common.settings_service import (
    SettingsService,
)
from splat_replay.application.services.common.subtitle_converter import (
    SubtitleConverter,
)
from splat_replay.application.services.editing.imported_video_renderer import (
    ImportedVideoRenderer,
)
from splat_replay.application.services.imported_video_service import (
    ImportedVideoService,
)
from splat_replay.application.services.process.auto_process_service import (
    AutoProcessService,
)
from splat_replay.application.services.playback.video_preview import (
    VideoPreviewService,
)
from splat_replay.application.use_cases import (
    AutoRecordingUseCase,
    UploadUseCase,
)
from splat_replay.application.use_cases.assets import (
    DeleteEditedVideoUseCase,
    DeleteRecordedVideoUseCase,
    GetEditUploadStatusUseCase,
    ListEditedVideosUseCase,
    ListRecordedVideosUseCase,
    StartEditUploadUseCase,
)
from splat_replay.application.use_cases.history.list_battle_history import (
    ListBattleHistoryUseCase,
)
from splat_replay.application.use_cases.metadata import (
    GetRecordedSubtitleStructuredUseCase,
    UpdateRecordedMetadataUseCase,
    UpdateRecordedSubtitleStructuredUseCase,
)
from splat_replay.domain.config import AppSettings, ImageMatchingSettings
from splat_replay.domain.services import FrameAnalyzer
from splat_replay.infrastructure.adapters.system.gui_runtime_port_adapter import (
    GuiRuntimePortAdapter,
)
from splat_replay.infrastructure.adapters.capture.imported_video_frame_reader import (
    OpenCVImportedVideoFrameReader,
)
from splat_replay.infrastructure.di import configure_container, resolve
from splat_replay.infrastructure.repositories.imported_video_repo import (
    FileImportedVideoRepository,
)
from splat_replay.application.services.editing.editing_projects import (
    EditingProjectsService,
)
from splat_replay.infrastructure.di.runtime_profile import (
    resolve_runtime_profile,
)
from splat_replay.infrastructure.filesystem import (
    ASSETS_DIR,
    PROJECT_ROOT,
    RUNTIME_ROOT,
)
from splat_replay.infrastructure.test_input import (
    resolve_configured_test_video,
)
from splat_replay.interface.web.app_factory import create_app as create_web_app
from splat_replay.interface.web.server import WebAPIServer
from structlog.stdlib import BoundLogger


def build_web_api_server(container: punq.Container) -> WebAPIServer:
    """Resolve dependencies and assemble WebAPIServer."""
    auto_recorder = resolve(container, AutoRecorder)
    auto_process_service = resolve(container, AutoProcessService)
    progress_store = resolve(container, ProgressEventStore)
    device_checker = resolve(container, DeviceChecker)
    recording_preparation_service = resolve(
        container, RecordingPreparationService
    )
    settings_service = resolve(container, SettingsService)
    event_bus_port = resolve(container, EventBusPort)
    frame_source = resolve(container, GuiRuntimePortAdapter)
    frame_preview = resolve(container, FramePreviewPort)
    video_preview_service = resolve(container, VideoPreviewService)
    upload_use_case = resolve(container, UploadUseCase)

    def auto_recording_use_case_factory() -> AutoRecordingUseCase:
        return resolve(container, AutoRecordingUseCase)

    setup_service = resolve(container, SetupService)
    system_check_service = resolve(container, SystemCheckService)
    system_setup_service = resolve(container, SystemSetupService)
    error_handler = resolve(container, ErrorHandler)
    logger = resolve(container, BoundLogger)

    list_recorded_videos_uc = resolve(container, ListRecordedVideosUseCase)
    delete_recorded_video_uc = resolve(container, DeleteRecordedVideoUseCase)
    list_edited_videos_uc = resolve(container, ListEditedVideosUseCase)
    delete_edited_video_uc = resolve(container, DeleteEditedVideoUseCase)
    get_edit_upload_status_uc = resolve(container, GetEditUploadStatusUseCase)
    start_edit_upload_uc = resolve(container, StartEditUploadUseCase)
    update_recorded_metadata_uc = resolve(
        container, UpdateRecordedMetadataUseCase
    )
    get_recorded_subtitle_structured_uc = resolve(
        container, GetRecordedSubtitleStructuredUseCase
    )
    update_recorded_subtitle_structured_uc = resolve(
        container, UpdateRecordedSubtitleStructuredUseCase
    )
    list_battle_history_uc = resolve(container, ListBattleHistoryUseCase)

    # 録画ファイル保存先を取得
    app_settings = resolve(container, AppSettings)
    base_dir = app_settings.storage.base_dir
    imported_video_service = ImportedVideoService(
        renderer=ImportedVideoRenderer(
            thumbnail_assets=resolve(container, ThumbnailAssetsPort),
            logger=resolve(container, LoggerPort),
            config=resolve(container, ConfigPort),
            paths=resolve(container, PathsPort),
            video_editor=resolve(container, VideoEditorPort),
            subtitle_editor=resolve(container, SubtitleEditorPort),
            image_selector=container.resolve(ImageSelector),
            text_to_speech=resolve(container, TextToSpeechPort),
            rule_image_resolver=resolve(
                container, ThumbnailRuleImageResolverPort
            ),
            file_system=resolve(container, FileSystemPort),
        ),
        repository=FileImportedVideoRepository(base_dir),
        frame_reader=OpenCVImportedVideoFrameReader(),
        probe=resolve(container, ImportedVideoProbePort),
        video_editor=resolve(container, VideoEditorPort),
        frame_preview=frame_preview,
        analyzer=resolve(container, FrameAnalyzer),
        subtitle_converter=resolve(container, SubtitleConverter),
        weapon_recognition_factory=resolve(
            container, ImportedVideoWeaponRecognitionFactoryPort
        ),
        logger=resolve(container, LoggerPort),
    )

    def preview_mode_resolver() -> Literal["live_capture", "video_file"]:
        return (
            "video_file"
            if resolve_configured_test_video() is not None
            else "live_capture"
        )

    async def speech_test_fn(
        mic_device_name: str,
        *,
        overrides: Dict[str, Any] | None = None,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        import asyncio
        import queue as queue_module

        from splat_replay.domain.events import (
            DomainEvent,
            SpeechRecognized,
            SpeechRecognizerListening,
        )
        from splat_replay.infrastructure.adapters.audio.integrated_speech_recognition import (
            IntegratedSpeechRecognizer,
        )
        from splat_replay.infrastructure.adapters.audio.speech_transcriber import (
            SpeechTranscriber,
        )
        from splat_replay.infrastructure.config import load_settings_from_toml

        settings = load_settings_from_toml()
        speech_settings = settings.speech_transcriber

        if not speech_settings.groq_api_key.get_secret_value().strip():
            raise ValueError(
                "Groq API キーが設定されていません。設定を保存してから再度お試しください。"
            )

        # バトル中と全く同じパイプラインでテストする
        # 設定フォームの保存前の値で上書きする
        speech_settings.mic_device_name = mic_device_name
        if overrides:
            # enabled 以外の全フィールドを上書き対象とする
            allowed_fields = set(
                type(speech_settings).__annotations__.keys()
            ) - {"enabled"}
            for key, value in overrides.items():
                if key in allowed_fields and hasattr(speech_settings, key):
                    if key == "groq_api_key":
                        from pydantic import SecretStr

                        setattr(
                            speech_settings,
                            key,
                            SecretStr(str(value)),
                        )
                    else:
                        setattr(speech_settings, key, value)

        event_queue: queue_module.Queue[DomainEvent] = queue_module.Queue()

        class _TestEventPublisher:
            def publish_domain_event(self, event: DomainEvent) -> None:
                event_queue.put(event)

        speech_recognizer = IntegratedSpeechRecognizer(speech_settings, logger)
        transcriber = SpeechTranscriber(
            speech_settings,
            speech_recognizer,
            logger,
            event_publisher=_TestEventPublisher(),
        )

        transcriber.start()
        try:
            while True:
                events: list[DomainEvent] = []
                while not event_queue.empty():
                    try:
                        events.append(event_queue.get_nowait())
                    except queue_module.Empty:
                        break
                for event in events:
                    if isinstance(event, SpeechRecognized):
                        yield {
                            "type": "recognized",
                            "text": event.text,
                        }
                    elif isinstance(event, SpeechRecognizerListening):
                        yield {"type": "listening"}
                if not events:
                    await asyncio.sleep(0.3)
        finally:
            transcriber.stop()

    server = WebAPIServer(
        settings_service=settings_service,
        setup_service=setup_service,
        system_check_service=system_check_service,
        system_setup_service=system_setup_service,
        error_handler=error_handler,
        logger=logger,
        device_checker=device_checker,
        recording_preparation_service=recording_preparation_service,
        upload_use_case=upload_use_case,
        auto_recording_use_case_factory=auto_recording_use_case_factory,
        auto_recorder=auto_recorder,
        auto_process_service=auto_process_service,
        progress_store=progress_store,
        event_bus=event_bus_port,
        frame_source=frame_source,
        frame_preview=frame_preview,
        video_preview_service=video_preview_service,
        preview_mode_resolver=preview_mode_resolver,
        project_root=PROJECT_ROOT,
        runtime_root=RUNTIME_ROOT,
        base_dir=base_dir,
        assets_dir=ASSETS_DIR,
        imported_video_service=imported_video_service,
        editing_projects_service=resolve(container, EditingProjectsService),
        # Assets Use Cases
        list_recorded_videos_uc=list_recorded_videos_uc,
        delete_recorded_video_uc=delete_recorded_video_uc,
        list_edited_videos_uc=list_edited_videos_uc,
        delete_edited_video_uc=delete_edited_video_uc,
        get_edit_upload_status_uc=get_edit_upload_status_uc,
        start_edit_upload_uc=start_edit_upload_uc,
        # Metadata Use Cases
        update_recorded_metadata_uc=update_recorded_metadata_uc,
        get_recorded_subtitle_structured_uc=get_recorded_subtitle_structured_uc,
        update_recorded_subtitle_structured_uc=update_recorded_subtitle_structured_uc,
        # History Use Cases
        list_battle_history_uc=list_battle_history_uc,
        # Speech test
        speech_test_fn=speech_test_fn,
    )
    server.decoration_board = resolve(container, DecorationBoard)
    server.thumbnail_design_service = ThumbnailDesignService(
        resolve(container, ThumbnailAssetsPort),
        ThumbnailGenerator(
            resolve(container, LoggerPort),
            resolve(container, PathsPort),
            container.resolve(ImageSelector),
            resolve(container, FileSystemPort),
            resolve(container, ThumbnailRuleImageResolverPort),
            resolve(container, ThumbnailAssetsPort),
        ),
    )
    matching_settings = resolve(container, ImageMatchingSettings)
    weapon_names: set[str] = set()
    for key in matching_settings.matcher_groups.get("weapon_templates", []):
        config = matching_settings.matchers.get(key)
        if config is None or not config.template_path:
            continue
        stem = Path(config.template_path.replace("\\", "/")).stem.casefold()
        if "_variant" not in stem and not stem.endswith("_mask"):
            weapon_names.add(config.name or key)
    server.weapon_names = tuple(sorted(weapon_names))
    return server


def create_app(
    container: punq.Container | None = None, enable_lifespan: bool = True
) -> FastAPI:
    """Create the FastAPI app with resolved dependencies.

    Args:
        container: DIコンテナ（None の場合は新規作成）
        enable_lifespan: lifespan イベントを有効化するか（テスト時は False）

    Returns:
        FastAPIアプリケーション
    """
    if container is None:
        container = configure_container(profile=resolve_runtime_profile())
    server = build_web_api_server(container)
    macos_notification_sender: DesktopNotificationPort | None = None
    if sys.platform == "darwin":
        from splat_replay.infrastructure.adapters.system.macos_notification import (
            MacOSNotificationAdapter,
        )

        macos_notification_sender = MacOSNotificationAdapter()
    return create_web_app(
        server,
        enable_lifespan=enable_lifespan,
        macos_notification_sender=macos_notification_sender,
    )


# Expose a factory for uvicorn's --factory mode.
app = create_app

__all__ = ["app", "create_app", "build_web_api_server"]
