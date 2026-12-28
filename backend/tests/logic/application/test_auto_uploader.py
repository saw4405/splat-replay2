"""AutoUploader の実行制御を検証する。

分類: logic
"""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from splat_replay.application.interfaces import (
    ConfigPort,
    FileSystemPort,
    LoggerPort,
    UploadPort,
    VideoAssetRepositoryPort,
    VideoEditorPort,
)
from splat_replay.application.services.common.progress import ProgressReporter
from splat_replay.application.services.upload.auto_uploader import AutoUploader


@pytest.mark.asyncio
async def test_reset_cancel_allows_new_execution() -> None:
    repo = MagicMock()
    repo.list_edited.return_value = []
    progress = MagicMock()
    uploader = AutoUploader(
        uploader=cast(UploadPort, MagicMock()),
        video_editor=cast(VideoEditorPort, MagicMock()),
        config=cast(ConfigPort, MagicMock()),
        repo=cast(VideoAssetRepositoryPort, repo),
        logger=cast(LoggerPort, MagicMock()),
        file_system=cast(FileSystemPort, MagicMock()),
        progress=cast(ProgressReporter, progress),
    )
    uploader._cancelled = True
    uploader.reset_cancel()

    uploaded = await uploader.execute()

    assert uploader._cancelled is False
    assert uploaded == 0
    progress.start_task.assert_not_called()


@pytest.mark.asyncio
async def test_execute_keeps_edited_video_when_upload_fails() -> None:
    video = Path("edited/failed.mkv")
    repo = MagicMock()
    repo.list_edited.return_value = [video]
    repo.get_edited_metadata.return_value = {}
    repo.get_edited_thumbnail.return_value = None
    repo.get_edited_subtitle.return_value = None
    upload_port = MagicMock()
    upload_port.upload.side_effect = RuntimeError("upload failed")
    video_editor = MagicMock()
    video_editor.get_metadata = AsyncMock(return_value={"title": "failed"})
    uploader = AutoUploader(
        uploader=cast(UploadPort, upload_port),
        video_editor=cast(VideoEditorPort, video_editor),
        config=cast(ConfigPort, MagicMock()),
        repo=cast(VideoAssetRepositoryPort, repo),
        logger=cast(LoggerPort, MagicMock()),
        file_system=cast(FileSystemPort, MagicMock()),
        progress=cast(ProgressReporter, MagicMock()),
    )

    with pytest.raises(RuntimeError, match="upload failed"):
        await uploader.execute()

    repo.delete_edited.assert_not_called()


@pytest.mark.asyncio
async def test_execute_deletes_edited_video_after_upload_succeeds() -> None:
    video = Path("edited/succeeded.mkv")
    repo = MagicMock()
    repo.list_edited.return_value = [video]
    repo.get_edited_metadata.return_value = {}
    repo.get_edited_thumbnail.return_value = None
    repo.get_edited_subtitle.return_value = None
    repo.delete_edited.return_value = True
    video_editor = MagicMock()
    video_editor.get_metadata = AsyncMock(return_value={"title": "succeeded"})
    uploader = AutoUploader(
        uploader=cast(UploadPort, MagicMock()),
        video_editor=cast(VideoEditorPort, video_editor),
        config=cast(ConfigPort, MagicMock()),
        repo=cast(VideoAssetRepositoryPort, repo),
        logger=cast(LoggerPort, MagicMock()),
        file_system=cast(FileSystemPort, MagicMock()),
        progress=cast(ProgressReporter, MagicMock()),
    )

    uploaded = await uploader.execute()

    assert uploaded == 1
    repo.delete_edited.assert_called_once_with(video)


@pytest.mark.asyncio
async def test_execute_retains_edited_video_after_success_when_enabled() -> (
    None
):
    video = Path("edited/succeeded.mkv")
    repo = MagicMock()
    repo.list_edited.return_value = [video]
    repo.get_edited_metadata.return_value = {}
    repo.get_edited_thumbnail.return_value = None
    repo.get_edited_subtitle.return_value = None
    config = MagicMock()
    config.get_video_storage_settings.return_value = SimpleNamespace(
        keep_edited_after_upload=True
    )
    video_editor = MagicMock()
    video_editor.get_metadata = AsyncMock(return_value={"title": "succeeded"})
    uploader = AutoUploader(
        uploader=cast(UploadPort, MagicMock()),
        video_editor=cast(VideoEditorPort, video_editor),
        config=cast(ConfigPort, config),
        repo=cast(VideoAssetRepositoryPort, repo),
        logger=cast(LoggerPort, MagicMock()),
        file_system=cast(FileSystemPort, MagicMock()),
        progress=cast(ProgressReporter, MagicMock()),
    )

    await uploader.execute()

    repo.complete_pending_edited_retention.assert_called_once_with()
    repo.retain_edited.assert_called_once_with(video)
    repo.delete_edited.assert_not_called()


@pytest.mark.asyncio
async def test_pending_edited_retention_completes_before_upload_listing() -> (
    None
):
    events: list[str] = []
    repo = MagicMock()
    repo.complete_pending_edited_retention.side_effect = lambda: events.append(
        "retention resumed"
    )
    repo.list_edited.side_effect = lambda: events.append("list edited") or []
    uploader = AutoUploader(
        uploader=cast(UploadPort, MagicMock()),
        video_editor=cast(VideoEditorPort, MagicMock()),
        config=cast(ConfigPort, MagicMock()),
        repo=cast(VideoAssetRepositoryPort, repo),
        logger=cast(LoggerPort, MagicMock()),
        file_system=cast(FileSystemPort, MagicMock()),
        progress=cast(ProgressReporter, MagicMock()),
    )

    await uploader.execute()

    assert events == ["retention resumed", "list edited"]


@pytest.mark.asyncio
async def test_execute_keeps_edited_video_when_upload_is_cancelled() -> None:
    video = Path("edited/cancelled.mkv")
    repo = MagicMock()
    repo.list_edited.return_value = [video]
    repo.get_edited_metadata.return_value = {}
    repo.get_edited_thumbnail.return_value = None
    repo.get_edited_subtitle.return_value = None
    upload_port = MagicMock()
    video_editor = MagicMock()
    video_editor.get_metadata = AsyncMock(return_value={"title": "cancelled"})
    progress = MagicMock()
    uploader = AutoUploader(
        uploader=cast(UploadPort, upload_port),
        video_editor=cast(VideoEditorPort, video_editor),
        config=cast(ConfigPort, MagicMock()),
        repo=cast(VideoAssetRepositoryPort, repo),
        logger=cast(LoggerPort, MagicMock()),
        file_system=cast(FileSystemPort, MagicMock()),
        progress=cast(ProgressReporter, progress),
    )

    def cancel_upload(*args: object, **kwargs: object) -> None:
        _ = args
        cancel_check = kwargs["cancel_check"]
        assert callable(cancel_check)
        uploader.request_cancel()
        raise asyncio.CancelledError

    upload_port.upload.side_effect = cancel_upload

    uploaded = await uploader.execute()

    assert uploaded == 0
    repo.delete_edited.assert_not_called()
    progress.finish.assert_called_once_with(
        "auto_upload", False, "自動アップロードをキャンセルしました"
    )


@pytest.mark.asyncio
async def test_cancel_after_upload_success_deletes_only_completed_video() -> (
    None
):
    completed = Path("edited/completed.mkv")
    pending = Path("edited/pending.mkv")
    repo = MagicMock()
    repo.list_edited.return_value = [completed, pending]
    repo.get_edited_metadata.return_value = {}
    repo.get_edited_thumbnail.return_value = None
    repo.get_edited_subtitle.return_value = None
    repo.delete_edited.return_value = True
    upload_port = MagicMock()
    video_editor = MagicMock()
    video_editor.get_metadata = AsyncMock(
        side_effect=[
            {"title": "completed"},
            {"title": "pending"},
        ]
    )
    uploader = AutoUploader(
        uploader=cast(UploadPort, upload_port),
        video_editor=cast(VideoEditorPort, video_editor),
        config=cast(ConfigPort, MagicMock()),
        repo=cast(VideoAssetRepositoryPort, repo),
        logger=cast(LoggerPort, MagicMock()),
        file_system=cast(FileSystemPort, MagicMock()),
        progress=cast(ProgressReporter, MagicMock()),
    )

    def complete_then_cancel(*args: object, **kwargs: object) -> None:
        _ = args, kwargs
        uploader.request_cancel()

    upload_port.upload.side_effect = complete_then_cancel

    uploaded = await uploader.execute()

    assert uploaded == 1
    repo.delete_edited.assert_called_once_with(completed)
    upload_port.upload.assert_called_once()
