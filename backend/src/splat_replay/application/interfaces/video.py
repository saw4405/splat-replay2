"""Video processing ports (editing, repository)."""

from __future__ import annotations

from pathlib import Path
from collections.abc import Collection
from typing import Callable, Optional, Protocol

from splat_replay.application.interfaces.data import FileStats
from splat_replay.domain.models import Frame, RecordingMetadata, VideoAsset


class VideoPreviewError(RuntimeError):
    """動画プレビューを生成できない場合のエラー。"""


class VideoPreviewUnavailableError(VideoPreviewError):
    """FFmpeg / FFprobe を実行できない場合のエラー。"""


class VideoPreviewPort(Protocol):
    """再生用 MP4 の一時生成を提供するポート。"""

    async def create_mp4_preview(self, source: Path) -> Path:
        """MKV からブラウザー再生用 MP4 を生成して返す。"""
        ...

    async def close(self) -> None:
        """一時プレビュー領域と実行中の生成処理を破棄する。"""
        ...


class FramePreviewPort(Protocol):
    """進捗表示用フレーム画像を提供するポート。"""

    async def extract_frame(
        self,
        video: Path,
        seconds: float,
        *,
        max_width: int | None = None,
    ) -> bytes | None:
        """元動画から指定秒数のPNGフレームを抽出する。"""
        ...


class VideoEditorPort(Protocol):
    """動画編集処理を提供するポート。"""

    async def merge(
        self,
        clips: list[Path],
        output: Path,
        *,
        metadata: dict[str, str] | None = None,
        thumbnail: bytes | None = None,
        disposable: Collection[Path] = (),
        on_progress: Optional[Callable[[float, Optional[str]], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> Path:
        """動画をつなぎ、題名などとサムネイルも同じ1回の書き出しで入れる。

        disposable に挙げた clips は、読み終えたものから消して容量を空ける。
        """
        ...

    async def cut_segment(
        self,
        source: Path,
        start_seconds: float,
        end_seconds: float,
        output: Path,
        *,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> Path:
        """動画から指定範囲を正確に再エンコードして切り出す。"""
        ...

    async def embed_metadata(
        self,
        path: Path,
        metadata: dict[str, str],
        *,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Embed metadata into video file."""
        ...

    async def embed_metadata_and_thumbnail(
        self,
        path: Path,
        metadata: dict[str, str],
        thumbnail: bytes,
        *,
        on_progress: Optional[Callable[[float, Optional[str]], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Embed metadata and thumbnail into video file in one pass."""
        ...

    async def get_metadata(self, path: Path) -> dict[str, str]:
        """Get metadata from video file."""
        ...

    async def embed_subtitle(
        self,
        path: Path,
        srt: str,
        *,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Embed subtitle into video file."""
        ...

    async def get_subtitle(self, path: Path) -> Optional[str]:
        """Get subtitle from video file."""
        ...

    async def embed_thumbnail(
        self,
        path: Path,
        thumbnail: bytes,
        *,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Embed thumbnail into video file."""
        ...

    async def get_thumbnail(self, path: Path) -> Optional[bytes]:
        """Get thumbnail from video file."""
        ...

    async def change_volume(
        self,
        path: Path,
        multiplier: float,
        *,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Change audio volume by multiplier."""
        ...

    async def get_video_length(self, path: Path) -> Optional[float]:
        """Get video length in seconds."""
        ...

    async def add_audio_track(
        self,
        path: Path,
        audio: Path,
        *,
        stream_title: Optional[str] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
    ) -> None:
        """Add audio track to video."""
        ...

    async def list_video_devices(self) -> list[str]:
        """List available video capture devices."""
        ...


class VideoAssetRepositoryPort(Protocol):
    """動画ファイルを保存・管理するポート."""

    def get_recorded_dir(self) -> Path:
        """Get recorded videos directory."""
        ...

    def get_edited_dir(self) -> Path:
        """Get edited videos directory."""
        ...

    def save_recording(
        self,
        video: Path,
        srt: Path | None,
        screenshot: Frame | None,
        metadata: RecordingMetadata,
    ) -> VideoAsset:
        """Save recorded video with metadata."""
        ...

    def get_asset(self, video: Path) -> VideoAsset | None:
        """Get video asset by path."""
        ...

    def get_file_stats(self, video: Path) -> FileStats | None:
        """Get file stats for a video path."""
        ...

    def has_subtitle(self, video: Path) -> bool:
        """Check if subtitle sidecar exists."""
        ...

    def has_thumbnail(self, video: Path) -> bool:
        """Check if thumbnail sidecar exists."""
        ...

    def save_edited_metadata(
        self, video: Path, metadata: RecordingMetadata
    ) -> None:
        """Save edited video metadata."""
        ...

    def list_recordings(self) -> list[VideoAsset]:
        """List all recorded videos."""
        ...

    def delete_recording(self, video: Path) -> bool:
        """Delete recorded video."""
        ...

    def retain_recording(self, video: Path) -> Path:
        """保管先へ元録画と関連ファイルを移す。"""
        ...

    def complete_pending_recording_retention(
        self, *, excluded: frozenset[Path] = frozenset()
    ) -> None:
        """中断した元録画の保持処理を再開する。"""
        ...

    def get_subtitle(self, video: Path) -> Optional[str]:
        """Get subtitle for recorded video."""
        ...

    def save_subtitle(self, video: Path, content: str) -> bool:
        """Save subtitle for recorded video."""
        ...

    def save_edited(self, video: Path) -> Path:
        """Save edited video."""
        ...

    def list_edited(self) -> list[Path]:
        """List all edited videos."""
        ...

    def delete_edited(self, video: Path) -> bool:
        """Delete edited video."""
        ...

    def retain_edited(self, video: Path) -> Path:
        """保管先へ編集済み動画と関連ファイルを移す。"""
        ...

    def complete_pending_edited_retention(self) -> None:
        """中断した編集済み動画の保持処理を再開する。"""
        ...

    def get_edited_subtitle(self, video: Path) -> Optional[str]:
        """Get subtitle for edited video."""
        ...

    def save_edited_subtitle(self, video: Path, content: str) -> bool:
        """Save subtitle for edited video."""
        ...

    def get_edited_thumbnail(self, video: Path) -> Optional[bytes]:
        """Get thumbnail for edited video."""
        ...

    def save_edited_thumbnail(self, video: Path, data: bytes) -> bool:
        """Save thumbnail for edited video."""
        ...

    def get_edited_metadata(self, video: Path) -> Optional[dict[str, str]]:
        """Get metadata for edited video."""
        ...

    def save_edited_metadata_dict(
        self, video: Path, metadata: dict[str, str]
    ) -> bool:
        """Save metadata dict for edited video."""
        ...


class EditedSubtitleWriter(Protocol):
    """編集結果の字幕だけを保存する境界。"""

    def save_edited_subtitle(self, video: Path, content: str) -> bool: ...
