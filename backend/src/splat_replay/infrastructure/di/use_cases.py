"""DI Container: Use cases registration.

Phase 3 リファクタリング - ユースケースの登録を分離。
"""

from __future__ import annotations

from splat_replay.application.interfaces.thumbnail_design import (
    ThumbnailAssetsPort,
)

import punq

from splat_replay.application.interfaces import (
    BattleHistoryRepositoryPort,
    ConfigPort,
    FileSystemPort,
    ImageSelector,
    LoggerPort,
    PathsPort,
    ThumbnailRuleImageResolverPort,
    VideoAssetRepositoryPort,
    VideoEditorPort,
)
from splat_replay.application.services import BattleHistoryService
from splat_replay.application.services.common import SubtitleConverter
from splat_replay.application.services.editing import ThumbnailGenerator
from splat_replay.application.services.editing.editing_projects import (
    EditingProjectsService,
)
from splat_replay.application.use_cases import AutoUseCase, UploadUseCase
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
from splat_replay.domain.config import AppSettings


def register_app_usecases(container: punq.Container) -> None:
    """アプリケーションのユースケースを DI コンテナに登録する。"""
    # Services
    container.register(
        SubtitleConverter, SubtitleConverter, scope=punq.Scope.singleton
    )

    container.register(AutoUseCase, AutoUseCase)
    container.register(UploadUseCase, UploadUseCase)

    # Assets Use Cases - base_dir を注入する必要があるため factory で登録
    app_settings = container.resolve(AppSettings)
    base_dir = app_settings.storage.base_dir

    def list_recorded_videos_factory() -> ListRecordedVideosUseCase:
        return ListRecordedVideosUseCase(
            repository=container.resolve(VideoAssetRepositoryPort),
            logger=container.resolve(LoggerPort),
            base_dir=base_dir,
            video_editor=container.resolve(VideoEditorPort),
            timeline_editing=container.resolve(EditingProjectsService),
        )

    def delete_recorded_video_factory() -> DeleteRecordedVideoUseCase:
        return DeleteRecordedVideoUseCase(
            repository=container.resolve(VideoAssetRepositoryPort),
            logger=container.resolve(LoggerPort),
            base_dir=base_dir,
            timeline_editing=container.resolve(EditingProjectsService),
        )

    def list_edited_videos_factory() -> ListEditedVideosUseCase:
        logger = container.resolve(LoggerPort)
        file_system = container.resolve(FileSystemPort)
        return ListEditedVideosUseCase(
            repository=container.resolve(VideoAssetRepositoryPort),
            logger=logger,
            base_dir=base_dir,
            video_editor=container.resolve(VideoEditorPort),
            config=container.resolve(ConfigPort),
            thumbnail_generator=ThumbnailGenerator(
                thumbnail_assets=container.resolve(ThumbnailAssetsPort),
                logger=logger,
                paths=container.resolve(PathsPort),
                image_selector=container.resolve(ImageSelector),
                file_system=file_system,
                rule_image_resolver=container.resolve(
                    ThumbnailRuleImageResolverPort
                ),
            ),
            file_system=file_system,
        )

    def delete_edited_video_factory() -> DeleteEditedVideoUseCase:
        return DeleteEditedVideoUseCase(
            repository=container.resolve(VideoAssetRepositoryPort),
            logger=container.resolve(LoggerPort),
            base_dir=base_dir,
        )

    container.register(
        ListRecordedVideosUseCase, factory=list_recorded_videos_factory
    )
    container.register(
        DeleteRecordedVideoUseCase, factory=delete_recorded_video_factory
    )
    container.register(
        ListEditedVideosUseCase, factory=list_edited_videos_factory
    )
    container.register(
        DeleteEditedVideoUseCase, factory=delete_edited_video_factory
    )
    container.register(GetEditUploadStatusUseCase, GetEditUploadStatusUseCase)
    container.register(
        StartEditUploadUseCase,
        StartEditUploadUseCase,
        scope=punq.Scope.singleton,
    )

    # Metadata Use Cases - base_dir を注入する必要があるため factory で登録
    def update_recorded_metadata_factory() -> UpdateRecordedMetadataUseCase:
        return UpdateRecordedMetadataUseCase(
            repository=container.resolve(VideoAssetRepositoryPort),
            logger=container.resolve(LoggerPort),
            base_dir=base_dir,
            video_editor=container.resolve(VideoEditorPort),
            battle_history_service=container.resolve(BattleHistoryService),
            timeline_editing=container.resolve(EditingProjectsService),
        )

    def get_recorded_subtitle_structured_factory() -> (
        GetRecordedSubtitleStructuredUseCase
    ):
        return GetRecordedSubtitleStructuredUseCase(
            repository=container.resolve(VideoAssetRepositoryPort),
            logger=container.resolve(LoggerPort),
            base_dir=base_dir,
            converter=container.resolve(SubtitleConverter),
        )

    def update_recorded_subtitle_structured_factory() -> (
        UpdateRecordedSubtitleStructuredUseCase
    ):
        return UpdateRecordedSubtitleStructuredUseCase(
            repository=container.resolve(VideoAssetRepositoryPort),
            logger=container.resolve(LoggerPort),
            base_dir=base_dir,
            converter=container.resolve(SubtitleConverter),
        )

    container.register(
        UpdateRecordedMetadataUseCase, factory=update_recorded_metadata_factory
    )
    container.register(
        GetRecordedSubtitleStructuredUseCase,
        factory=get_recorded_subtitle_structured_factory,
    )
    container.register(
        UpdateRecordedSubtitleStructuredUseCase,
        factory=update_recorded_subtitle_structured_factory,
    )

    # History Use Cases
    def list_battle_history_factory() -> ListBattleHistoryUseCase:
        return ListBattleHistoryUseCase(
            repository=container.resolve(BattleHistoryRepositoryPort),
        )

    container.register(
        ListBattleHistoryUseCase, factory=list_battle_history_factory
    )
