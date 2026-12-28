"""DI Container: Application services registration.

Phase 3 リファクタリング - アプリケーションサービスの登録を分離。
"""

from __future__ import annotations

from typing import cast

from splat_replay.application.interfaces.recording import (
    VideoInputRecoveryPort,
)
from splat_replay.application.services.recording.recording_video_health import (
    RecordingVideoHealthService,
)

from splat_replay.application.interfaces.thumbnail_design import (
    ThumbnailAssetsPort,
)

import punq
from punq import Container

from splat_replay.application.interfaces import (
    BattleHistoryRepositoryPort,
    CaptureDevicePort,
    CapturePort,
    ClockPort,
    ConfigPort,
    DomainEventPublisher,
    EnvironmentPort,
    EventPublisher,
    FileSystemPort,
    FramePublisher,
    LoggerPort,
    OBSConfigurationCheckerPort,
    ReplayBootstrapResolverPort,
    RecorderWithTranscriptionPort,
    VideoAssetRepositoryPort,
    VideoPreviewPort,
    VideoRecorderPort,
    WeaponRecognitionPort,
    XPDetectionDiagnosticsPort,
    RequiredSetupIssueCachePort,
    PathsPort,
    ImageSelector,
    SubtitleEditorPort,
    TextToSpeechPort,
    UploadPort,
    ThumbnailRuleImageResolverPort,
    VideoEditorPort,
)
from splat_replay.application.services import (
    AutoEditor,
    AutoRecorder,
    AutoUploader,
    BattleHistoryService,
    DeviceChecker,
    ErrorHandler,
    PowerManager,
    ProgressReporter,
    ProgressEventStore,
    RecordingPreparationService,
    SettingsService,
    SetupService,
    SystemCheckService,
    SystemSetupService,
)
from splat_replay.application.services.checkers import (
    DistroAVChecker,
    FFMPEGChecker,
    FLACChecker,
    OBSChecker,
    TesseractChecker,
)
from splat_replay.application.services.common.queries import AssetQueryService
from splat_replay.application.services.editing.editing_projects import (
    EditingProjectsService,
)
from splat_replay.application.services.editing.decoration_board import (
    DecorationBoard,
)
from splat_replay.application.services.editing.match_decoration import (
    MatchDecorationService,
)
from splat_replay.application.services.editing.prepare_timeline import (
    PrepareTimeline,
)
from splat_replay.application.services.editing.subtitle_processor import (
    SubtitleProcessor,
)
from splat_replay.application.services.editing.title_description_generator import (
    TitleDescriptionGenerator,
)
from splat_replay.application.services.errors.error_logger import ErrorLogger
from splat_replay.application.services.process.auto_process_service import (
    AutoProcessService,
)
from splat_replay.application.services.playback.video_preview import (
    VideoPreviewService,
)
from splat_replay.application.services.recording.recording_audio_health import (
    RecordingAudioHealthService,
)
from splat_replay.application.use_cases.auto_recording_use_case import (
    AutoRecordingUseCase,
)
from splat_replay.domain.config import AppSettings
from splat_replay.domain.services import FrameAnalyzer
from splat_replay.domain.services.state_machine import (
    RecordState,
    StateMachine,
)
from splat_replay.infrastructure.adapters.capture.pillarbox_detector import (
    classify_pillarbox_frame,
)
from splat_replay.infrastructure.adapters.decoration.decorator import (
    SubprocessMatchDecorator,
)
from splat_replay.infrastructure.adapters.storage.editing_projects import (
    FileEditingProjectRepository,
)
from splat_replay.infrastructure.adapters.video.ffmpeg_waveform import (
    FfmpegWaveformExtractor,
)
from splat_replay.infrastructure.adapters.video.timeline_renderer import (
    FfmpegTimelineRenderer,
)
from splat_replay.infrastructure.adapters.system.ndi_runtime_checker import (
    NDIRuntimeChecker,
)
from splat_replay.infrastructure.adapters.system.obs_configuration_checker import (
    OBSConfigurationChecker,
)
from splat_replay.infrastructure.adapters.system.required_setup_issue_cache import (
    InMemoryRequiredSetupIssueCache,
)
from splat_replay.infrastructure.adapters.system.replay_runtime import (
    ReplayOBSConfigurationChecker,
    ReplaySoftwareChecker,
)
from splat_replay.infrastructure.di.runtime_profile import RuntimeProfile
from splat_replay.infrastructure.filesystem import (
    DECORATION_ASSETS_DIR,
    asset,
)
from splat_replay.infrastructure.test_input import (
    resolve_configured_test_video,
)
from structlog.stdlib import BoundLogger


def register_app_services(
    container: Container,
    profile: RuntimeProfile = RuntimeProfile.LIVE,
) -> None:
    """アプリケーションサービスを DI コンテナに登録する。"""
    app_settings = container.resolve(AppSettings)
    base_dir = app_settings.storage.base_dir

    container.register(
        RequiredSetupIssueCachePort,
        factory=InMemoryRequiredSetupIssueCache,
        scope=punq.Scope.singleton,
    )

    container.register(DeviceChecker, DeviceChecker)

    container.register(
        VideoPreviewService,
        factory=lambda: VideoPreviewService(
            container.resolve(VideoPreviewPort)
        ),
        scope=punq.Scope.singleton,
    )

    def recording_audio_health_service_factory() -> (
        RecordingAudioHealthService
    ):
        return RecordingAudioHealthService(
            recorder=container.resolve(VideoRecorderPort),
            capture_device=container.resolve(CaptureDevicePort),
            config=container.resolve(ConfigPort),
            power_state=lambda: container.resolve(
                AutoRecordingUseCase
            ).power_status(),
            logger=container.resolve(LoggerPort),
        )

    container.register(
        RecordingAudioHealthService,
        factory=recording_audio_health_service_factory,
        scope=punq.Scope.singleton,
    )

    container.register(
        RecordingPreparationService,
        RecordingPreparationService,
    )

    def battle_history_service_factory() -> BattleHistoryService:
        return BattleHistoryService(
            repository=container.resolve(BattleHistoryRepositoryPort),
            config=container.resolve(ConfigPort),
            logger=container.resolve(LoggerPort),
            base_dir=base_dir,
        )

    container.register(
        BattleHistoryService,
        factory=battle_history_service_factory,
        scope=punq.Scope.singleton,
    )

    # AutoRecorder に DomainEventPublisher を注入
    def auto_recorder_factory() -> AutoRecorder:
        state_machine = container.resolve(StateMachine)
        capture = container.resolve(CapturePort)
        analyzer = container.resolve(FrameAnalyzer)
        recorder = container.resolve(RecorderWithTranscriptionPort)
        asset_repository = container.resolve(VideoAssetRepositoryPort)
        logger = container.resolve(LoggerPort)
        weapon_recognizer = container.resolve(WeaponRecognitionPort)
        publisher = container.resolve(EventPublisher)
        frame_publisher = container.resolve(FramePublisher)
        domain_publisher = container.resolve(DomainEventPublisher)
        battle_history_service = container.resolve(BattleHistoryService)
        clock = container.resolve(ClockPort)
        xp_detection_diagnostics = container.resolve(
            XPDetectionDiagnosticsPort
        )

        return AutoRecorder(
            state_machine=state_machine,
            capture=capture,
            analyzer=analyzer,
            recorder=recorder,
            asset_repository=asset_repository,
            logger=logger,
            weapon_recognizer=weapon_recognizer,
            publisher=publisher,
            frame_publisher=frame_publisher,
            domain_publisher=domain_publisher,
            battle_history_service=battle_history_service,
            clock=clock,
            xp_detection_diagnostics=xp_detection_diagnostics,
            audio_health=container.resolve(RecordingAudioHealthService),
        )

    container.register(AutoRecorder, factory=auto_recorder_factory)

    # AutoRecordingUseCase の登録
    def auto_recording_use_case_factory() -> AutoRecordingUseCase:
        auto_recorder = container.resolve(AutoRecorder)
        capture = container.resolve(CapturePort)
        capture_device = container.resolve(CaptureDevicePort)
        logger = container.resolve(LoggerPort)
        replay_bootstrap_resolver = container.resolve(
            ReplayBootstrapResolverPort
        )

        return AutoRecordingUseCase(
            session_service=auto_recorder.session_service,
            frame_processor=auto_recorder.frame_processor,
            phase_handlers=auto_recorder.phase_handlers,
            context=auto_recorder.context,
            capture=capture,
            capture_producer=auto_recorder.capture_producer,
            publisher_worker=auto_recorder.publisher_worker,
            logger=logger,
            replay_bootstrap_resolver=replay_bootstrap_resolver,
            capture_device=capture_device,
            video_health=(
                RecordingVideoHealthService(
                    recorder=cast(
                        VideoInputRecoveryPort,
                        container.resolve(VideoRecorderPort),
                    ),
                    config=container.resolve(ConfigPort),
                    classify_frame=classify_pillarbox_frame,
                    logger=logger,
                    enabled=lambda: resolve_configured_test_video() is None,
                )
                if profile is RuntimeProfile.LIVE
                else None
            ),
        )

    container.register(
        AutoRecordingUseCase,
        factory=auto_recording_use_case_factory,
        scope=punq.Scope.singleton,
    )

    container.register(
        ProgressEventStore, ProgressEventStore, scope=punq.Scope.singleton
    )

    def progress_reporter_factory() -> ProgressReporter:
        publisher = container.resolve(EventPublisher)
        logger = container.resolve(LoggerPort)
        progress_store = container.resolve(ProgressEventStore)
        progress = ProgressReporter(publisher, logger)
        progress.add_listener(progress_store.record)
        return progress

    # ProgressReporter を生成
    container.register(
        ProgressReporter,
        factory=progress_reporter_factory,
    )

    def editing_projects_factory() -> EditingProjectsService:
        config = container.resolve(ConfigPort)
        file_system = container.resolve(FileSystemPort)
        video_editor = container.resolve(VideoEditorPort)
        logger = container.resolve(LoggerPort)
        recording_repository = container.resolve(VideoAssetRepositoryPort)
        root = container.resolve(PathsPort).get_config_dir() / "editing"
        return EditingProjectsService(
            config=config,
            repository=FileEditingProjectRepository(root),
            prepare_timeline=PrepareTimeline(video_editor, file_system),
            renderer=FfmpegTimelineRenderer(container.resolve(BoundLogger)),
            video_editor=video_editor,
            upload_port=container.resolve(UploadPort),
            settings_service=container.resolve(SettingsService),
            recording_repository=recording_repository,
            subtitle_processor=SubtitleProcessor(
                logger,
                config,
                container.resolve(SubtitleEditorPort),
                container.resolve(TextToSpeechPort),
                video_editor,
                recording_repository,
                file_system,
            ),
            title_generator=TitleDescriptionGenerator(
                logger, config, video_editor
            ),
            video_preview_service=container.resolve(VideoPreviewService),
            waveform_extractor=FfmpegWaveformExtractor(),
        )

    container.register(
        EditingProjectsService,
        factory=editing_projects_factory,
        scope=punq.Scope.singleton,
    )

    container.register(
        DecorationBoard, DecorationBoard, scope=punq.Scope.singleton
    )

    def match_decoration_factory() -> MatchDecorationService:
        logger = container.resolve(LoggerPort)
        state_machine = container.resolve(StateMachine)
        config_dir = container.resolve(PathsPort).get_config_dir()
        board = container.resolve(DecorationBoard)
        return MatchDecorationService(
            SubprocessMatchDecorator(
                assets_root=DECORATION_ASSETS_DIR,
                weapons_dir=asset("matching/weapon"),
                workspace_root=base_dir / "decorating",
                history_file=config_dir / "decoration_history.json",
                records_file=config_dir / "decoration_records.json",
                designs_file=config_dir / "decoration_thumbnails.json",
                icons_dir=asset("thumbnail"),
                is_recording=lambda: (
                    state_machine.state is not RecordState.STOPPED
                ),
                logger=logger,
                observer=board,
            ),
            logger,
            container.resolve(BattleHistoryRepositoryPort),
            board,
        )

    container.register(
        MatchDecorationService,
        factory=match_decoration_factory,
        scope=punq.Scope.singleton,
    )

    def auto_editor_factory() -> AutoEditor:
        return AutoEditor(
            repo=container.resolve(VideoAssetRepositoryPort),
            logger=container.resolve(LoggerPort),
            config=container.resolve(ConfigPort),
            paths=container.resolve(PathsPort),
            video_editor=container.resolve(VideoEditorPort),
            subtitle_editor=container.resolve(SubtitleEditorPort),
            image_selector=container.resolve(ImageSelector),
            text_to_speech=container.resolve(TextToSpeechPort),
            rule_image_resolver=container.resolve(
                ThumbnailRuleImageResolverPort
            ),
            file_system=container.resolve(FileSystemPort),
            progress=container.resolve(ProgressReporter),
            thumbnail_assets=container.resolve(ThumbnailAssetsPort),
            timeline_editing=container.resolve(EditingProjectsService),
            match_decoration=container.resolve(MatchDecorationService),
        )

    container.register(AutoEditor, factory=auto_editor_factory)
    container.register(AutoUploader, AutoUploader)
    container.register(SettingsService, SettingsService)
    container.register(
        AutoProcessService,
        AutoProcessService,
        timeline_editing=container.resolve(EditingProjectsService),
    )
    container.register(PowerManager, PowerManager)
    container.register(AssetQueryService, AssetQueryService)
    container.register(SetupService, SetupService)
    container.register(SystemSetupService, SystemSetupService)
    container.register(ErrorLogger, ErrorLogger)

    # ErrorHandler - Optional引数のため factory で登録
    def error_handler_factory() -> ErrorHandler:
        logger = container.resolve(LoggerPort)
        error_logger = container.resolve(ErrorLogger)
        return ErrorHandler(logger=logger, error_logger=error_logger)

    container.register(ErrorHandler, factory=error_handler_factory)

    # Software checkers
    if profile is RuntimeProfile.REPLAY:
        # REPLAY は外部 OBS / DistroAV / NDI の存在だけを固定観測にする。
        # FFmpeg、FLAC、Tesseract、フォント、OAuth JSON は実検査を保つ。
        container.register(OBSChecker, factory=ReplaySoftwareChecker)
        container.register(DistroAVChecker, factory=ReplaySoftwareChecker)
        container.register(NDIRuntimeChecker, factory=ReplaySoftwareChecker)
        container.register(
            OBSConfigurationCheckerPort,
            factory=ReplayOBSConfigurationChecker,
        )
    else:
        container.register(OBSChecker, OBSChecker)
        container.register(NDIRuntimeChecker, NDIRuntimeChecker)

    container.register(FFMPEGChecker, FFMPEGChecker)
    container.register(FLACChecker, FLACChecker)
    container.register(TesseractChecker, TesseractChecker)

    if profile is RuntimeProfile.LIVE:

        def distroav_checker_factory() -> DistroAVChecker:
            return DistroAVChecker(
                logger=container.resolve(LoggerPort),
                file_system=container.resolve(FileSystemPort),
                obs_checker=container.resolve(OBSChecker),
                environment=container.resolve(EnvironmentPort),
            )

        container.register(DistroAVChecker, factory=distroav_checker_factory)

    # SystemCheckService - Protocol型の依存を明示的に注入
    def system_check_service_factory() -> SystemCheckService:
        from splat_replay.application.interfaces import (
            PathsPort,
        )

        obs_checker = container.resolve(OBSChecker)
        ffmpeg_checker = container.resolve(FFMPEGChecker)
        tesseract_checker = container.resolve(TesseractChecker)
        flac_checker = container.resolve(FLACChecker)
        ndi_checker = container.resolve(NDIRuntimeChecker)
        distroav_checker = container.resolve(DistroAVChecker)
        paths = container.resolve(PathsPort)
        file_system = container.resolve(FileSystemPort)
        environment = container.resolve(EnvironmentPort)
        logger = container.resolve(LoggerPort)
        if profile is RuntimeProfile.REPLAY:
            obs_configuration_checker = container.resolve(
                OBSConfigurationCheckerPort
            )
        else:
            obs_configuration_checker = OBSConfigurationChecker(
                obs_checker=obs_checker,
                environment=environment,
                file_system=file_system,
                logger=logger,
            )

        return SystemCheckService(
            obs_checker=obs_checker,
            ffmpeg_checker=ffmpeg_checker,
            tesseract_checker=tesseract_checker,
            flac_checker=flac_checker,
            ndi_checker=ndi_checker,
            paths=paths,
            file_system=file_system,
            environment=environment,
            logger=logger,
            distroav_checker=distroav_checker,
            obs_configuration_checker=obs_configuration_checker,
        )

    container.register(
        SystemCheckService, factory=system_check_service_factory
    )
