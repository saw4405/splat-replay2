"""録画アセット管理のリポジトリ実装。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil

import cv2
from structlog.stdlib import BoundLogger

from splat_replay.application.interfaces import DomainEventPublisher
from splat_replay.application.metadata import recording_metadata_to_dict
from splat_replay.domain.events import (
    AssetEditedDeleted,
    AssetEditedSaved,
    AssetRecordedDeleted,
    AssetRecordedMetadataUpdated,
    AssetRecordedSaved,
    AssetRecordedSubtitleUpdated,
)
from splat_replay.domain.models import BattleResult, Frame, RecordingMetadata


class AssetFileOperations:
    """アセットファイル操作の共通ロジック。

    このクラスは以下の責務のみを持つ：
    - ファイル名生成
    - 関連ファイル（字幕/サムネイル/メタデータ）の読み書き
    - ファイルパス管理
    """

    def __init__(self, logger: BoundLogger) -> None:
        self.logger = logger

    def generate_filename(self, metadata: RecordingMetadata) -> str:
        """メタデータから統一的なファイル名を生成する。

        Args:
            metadata: 録画メタデータ

        Returns:
            拡張子を除いたファイル名
        """
        if metadata.started_at is None:
            raise ValueError("Metadata must have a started_at timestamp")

        if isinstance(metadata.result, BattleResult):
            parts = [metadata.started_at.strftime("%Y%m%d_%H%M%S")]
            if metadata.result.match is not None:
                parts.append(metadata.result.match.value)
            if metadata.result.rule is not None:
                parts.append(metadata.result.rule.value)
            if metadata.judgement is not None:
                parts.append(metadata.judgement.value)
            if metadata.result.stage is not None:
                parts.append(metadata.result.stage.value)
            return "_".join(parts)
        return metadata.started_at.strftime("%Y%m%d_%H%M%S")

    def save_subtitle(self, base_path: Path, content: str) -> bool:
        """字幕ファイルを保存する。

        Args:
            base_path: 動画ファイルパス
            content: 字幕内容

        Returns:
            成功した場合True
        """
        subtitle = base_path.with_suffix(".srt")
        try:
            subtitle.parent.mkdir(parents=True, exist_ok=True)
            subtitle.write_text(content, encoding="utf-8")
            return True
        except Exception as exc:  # noqa: BLE001
            self.logger.error(
                "字幕の保存に失敗しました", path=str(subtitle), error=str(exc)
            )
            return False

    def load_subtitle(self, base_path: Path) -> str | None:
        """字幕ファイルを読み込む。

        Args:
            base_path: 動画ファイルパス

        Returns:
            字幕内容。ファイルが存在しない場合はNone
        """
        subtitle = base_path.with_suffix(".srt")
        if not subtitle.exists():
            return None
        try:
            return subtitle.read_text(encoding="utf-8")
        except Exception as exc:  # noqa: BLE001
            self.logger.error(
                "字幕の読み込みに失敗しました",
                path=str(subtitle),
                error=str(exc),
            )
            return None

    def save_thumbnail(self, base_path: Path, data: bytes | Frame) -> bool:
        """サムネイルファイルを保存する。

        Args:
            base_path: 動画ファイルパス
            data: サムネイルデータ（バイトまたはnumpy配列）

        Returns:
            成功した場合True
        """
        thumbnail = base_path.with_suffix(".png")
        try:
            thumbnail.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(data, (bytes, bytearray)):
                thumbnail.write_bytes(bytes(data))
                return True
            success, buf = cv2.imencode(".png", data)
            if not success:
                self.logger.error(
                    "Thumbnail encoding failed", path=str(thumbnail)
                )
                return False
            with open(thumbnail, "wb") as f:
                f.write(buf.tobytes())
            return True
        except Exception as exc:  # noqa: BLE001
            self.logger.error(
                "サムネイルの保存に失敗しました",
                path=str(thumbnail),
                error=str(exc),
            )
            return False

    def load_thumbnail(self, base_path: Path) -> bytes | None:
        """サムネイルファイルを読み込む。

        Args:
            base_path: 動画ファイルパス

        Returns:
            サムネイルデータ。ファイルが存在しない場合はNone
        """
        thumbnail = base_path.with_suffix(".png")
        if not thumbnail.exists():
            return None
        try:
            return thumbnail.read_bytes()
        except Exception as exc:  # noqa: BLE001
            self.logger.error(
                "サムネイルの読み込みに失敗しました",
                path=str(thumbnail),
                error=str(exc),
            )
            return None

    def save_metadata(
        self, base_path: Path, metadata: RecordingMetadata | dict[str, str]
    ) -> bool:
        """メタデータファイルを保存する。

        Args:
            base_path: 動画ファイルパス
            metadata: メタデータ（RecordingMetadata または辞書）

        Returns:
            成功した場合True
        """
        metadata_path = base_path.with_suffix(".json")
        try:
            metadata_path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(metadata, RecordingMetadata):
                data = recording_metadata_to_dict(metadata)
            else:
                data = metadata
            metadata_path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            return True
        except Exception as exc:  # noqa: BLE001
            self.logger.error(
                "メタデータの保存に失敗しました",
                path=str(metadata_path),
                error=str(exc),
            )
            return False

    def load_metadata(self, base_path: Path) -> RecordingMetadata | None:
        """メタデータファイルを読み込む。

        Args:
            base_path: 動画ファイルパス

        Returns:
            メタデータ。ファイルが存在しない場合はNone
        """
        metadata_path = base_path.with_suffix(".json")
        if not metadata_path.exists():
            return None
        try:
            from splat_replay.application.services.editing.metadata_parser import (
                MetadataParser,
            )

            data = json.loads(metadata_path.read_text(encoding="utf-8"))
            return MetadataParser.from_dict(data)
        except Exception as exc:  # noqa: BLE001
            self.logger.error(
                "メタデータの読み込みに失敗しました",
                path=str(metadata_path),
                error=str(exc),
            )
            return None

    def load_metadata_dict(self, base_path: Path) -> dict[str, str] | None:
        """メタデータファイルを辞書として読み込む。

        Args:
            base_path: 動画ファイルパス

        Returns:
            メタデータ辞書。ファイルが存在しない場合はNone
        """
        metadata_path = base_path.with_suffix(".json")
        if not metadata_path.exists():
            return None
        try:
            data = json.loads(metadata_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return None
            return {
                str(k): str(v) if v is not None else ""
                for k, v in data.items()
            }
        except Exception as exc:  # noqa: BLE001
            self.logger.error(
                "メタデータの読み込みに失敗しました",
                path=str(metadata_path),
                error=str(exc),
            )
            return None

    def delete_related_files(self, base_path: Path) -> None:
        """関連ファイル（字幕/サムネイル/メタデータ）を削除する。

        Args:
            base_path: 動画ファイルパス
        """
        for suffix in (".srt", ".png", ".json"):
            file_path = base_path.with_suffix(suffix)
            if file_path.exists():
                file_path.unlink(missing_ok=True)

    def retain_asset(self, video: Path, destination_dir: Path) -> Path:
        """関連ファイルを保全してから動画本体を保持先へ移す。

        sidecar はコピーして検証し、動画本体の rename が成功するまで
        元ファイルを残す。中断時は source 側の marker を使って再開する。
        """
        source = video.resolve()
        destination_dir.mkdir(parents=True, exist_ok=True)
        target = destination_dir / source.name
        marker = source.with_name(f".{source.name}.retention.json")

        if not marker.exists() and not source.exists():
            if target.is_file():
                return target
            raise FileNotFoundError(f"保持対象がありません: {source}")

        if marker.exists():
            payload = self._load_retention_marker(marker, source.name)
            sidecars = payload
        else:
            sidecars = [
                suffix
                for suffix in (".srt", ".png", ".json")
                if source.with_suffix(suffix).is_file()
            ]
            for candidate in (
                target,
                *(target.with_suffix(s) for s in (".srt", ".png", ".json")),
            ):
                if candidate.exists():
                    raise FileExistsError(
                        f"保持先に同名ファイルがあります: {candidate}"
                    )
            if not source.is_file():
                raise FileNotFoundError(f"保持対象がありません: {source}")
            self._ensure_same_filesystem(source, destination_dir)
            self._write_retention_marker(marker, source.name, sidecars)

        if source.exists():
            if target.exists():
                raise FileExistsError(
                    f"保持先に同名ファイルがあります: {target}"
                )
            self._ensure_same_filesystem(source, destination_dir)

        for suffix in sidecars:
            source_sidecar = source.with_suffix(suffix)
            target_sidecar = target.with_suffix(suffix)
            temporary = target_sidecar.with_name(
                f".{target_sidecar.name}.retaining"
            )

            if target_sidecar.exists():
                if source_sidecar.exists() and (
                    source_sidecar.read_bytes() != target_sidecar.read_bytes()
                ):
                    raise FileExistsError(
                        f"保持先の関連ファイルが一致しません: {target_sidecar}"
                    )
                continue

            if not source_sidecar.is_file():
                raise FileNotFoundError(
                    f"保持対象の関連ファイルがありません: {source_sidecar}"
                )

            temporary.unlink(missing_ok=True)
            shutil.copy2(source_sidecar, temporary)
            if temporary.read_bytes() != source_sidecar.read_bytes():
                raise OSError(
                    f"関連ファイルのコピーを検証できません: {source_sidecar}"
                )
            if target_sidecar.exists():
                raise FileExistsError(
                    f"保持先に同名ファイルがあります: {target_sidecar}"
                )
            temporary.rename(target_sidecar)

        if source.exists():
            source.rename(target)
        elif not target.is_file():
            raise FileNotFoundError(
                f"保持元と保持先の両方に動画がありません: {source}"
            )

        for suffix in sidecars:
            source.with_suffix(suffix).unlink(missing_ok=True)
            target.with_name(
                f".{target.with_suffix(suffix).name}.retaining"
            ).unlink(missing_ok=True)
        marker.unlink(missing_ok=True)
        marker.with_suffix(f"{marker.suffix}.tmp").unlink(missing_ok=True)
        return target

    def discard_pending_retention(
        self, source: Path, destination_dir: Path
    ) -> None:
        """元動画の明示削除に先立ち、中断したコピーの記録を解消する。"""
        marker = source.with_name(f".{source.name}.retention.json")
        target = destination_dir / source.name
        if not marker.is_file() or target.exists():
            return

        for suffix in self._load_retention_marker(marker, source.name):
            source_sidecar = source.with_suffix(suffix)
            target_sidecar = target.with_suffix(suffix)
            temporary = target_sidecar.with_name(
                f".{target_sidecar.name}.retaining"
            )
            temporary.unlink(missing_ok=True)
            if (
                target_sidecar.is_file()
                and source_sidecar.is_file()
                and target_sidecar.read_bytes() == source_sidecar.read_bytes()
            ):
                target_sidecar.unlink()

        marker.with_suffix(f"{marker.suffix}.tmp").unlink(missing_ok=True)
        marker.unlink()

    def list_pending_retention(self, source_dir: Path) -> list[Path]:
        """source directory に残る保持途中 marker の対象を返す。"""
        pending: list[Path] = []
        for marker in source_dir.glob(".*.retention.json"):
            source_name = marker.name[1 : -len(".retention.json")]
            self._load_retention_marker(marker, source_name)
            pending.append(source_dir / source_name)
        return pending

    @staticmethod
    def _load_retention_marker(marker: Path, source_name: str) -> list[str]:
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"保持処理の記録を読めません: {marker}"
            ) from exc

        if (
            not isinstance(data, dict)
            or data.get("version") != 1
            or data.get("source_name") != source_name
            or not isinstance(data.get("sidecars"), list)
            or not all(
                isinstance(suffix, str) and suffix in (".srt", ".png", ".json")
                for suffix in data["sidecars"]
            )
        ):
            raise RuntimeError(f"保持処理の記録が不正です: {marker}")
        return data["sidecars"]

    @staticmethod
    def _write_retention_marker(
        marker: Path, source_name: str, sidecars: list[str]
    ) -> None:
        temporary = marker.with_suffix(f"{marker.suffix}.tmp")
        temporary.unlink(missing_ok=True)
        temporary.write_text(
            json.dumps(
                {
                    "version": 1,
                    "source_name": source_name,
                    "sidecars": sidecars,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        if marker.exists():
            raise FileExistsError(f"保持処理の記録が既にあります: {marker}")
        os.rename(temporary, marker)

    @staticmethod
    def _ensure_same_filesystem(source: Path, destination_dir: Path) -> None:
        if source.parent.stat().st_dev != destination_dir.stat().st_dev:
            raise OSError(
                f"保持元と保持先が別ファイルシステムです: {source} -> {destination_dir}"
            )


class AssetEventPublisher:
    """アセット操作のイベント発行を担当するクラス。

    このクラスは以下の責務のみを持つ：
    - アセット操作イベントの発行
    - イベントデータの構築
    """

    def __init__(self, publisher: DomainEventPublisher) -> None:
        self._publisher = publisher

    def publish_recorded_saved(
        self,
        video: Path,
        has_subtitle: bool,
        has_thumbnail: bool,
        started_at: str | None,
    ) -> None:
        """録画保存イベントを発行する。"""
        import structlog

        logger = structlog.get_logger()
        logger.info(
            "ASSET_RECORDED_SAVED イベント発行",
            video=str(video),
            has_subtitle=has_subtitle,
            has_thumbnail=has_thumbnail,
        )
        self._publisher.publish_domain_event(
            AssetRecordedSaved(
                video=str(video),
                has_subtitle=has_subtitle,
                has_thumbnail=has_thumbnail,
                started_at=started_at,
            )
        )

    def publish_recorded_deleted(self, video: Path) -> None:
        """録画削除イベントを発行する。"""
        self._publisher.publish_domain_event(
            AssetRecordedDeleted(video=str(video))
        )

    def publish_recorded_metadata_updated(self, video: Path) -> None:
        """録画メタデータ更新イベントを発行する。"""
        self._publisher.publish_domain_event(
            AssetRecordedMetadataUpdated(video=str(video))
        )

    def publish_recorded_subtitle_updated(self, video: Path) -> None:
        """録画字幕更新イベントを発行する。"""
        self._publisher.publish_domain_event(
            AssetRecordedSubtitleUpdated(video=str(video))
        )

    def publish_edited_saved(self, video: Path) -> None:
        """編集済み保存イベントを発行する。"""
        self._publisher.publish_domain_event(
            AssetEditedSaved(video=str(video))
        )

    def publish_edited_deleted(self, video: Path) -> None:
        """編集済み削除イベントを発行する。"""
        self._publisher.publish_domain_event(
            AssetEditedDeleted(video=str(video))
        )
