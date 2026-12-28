"""録画済み動画の自動編集サービス。

Phase 9 リファクタリング:
- VideoGroupingService: グループ化ロジックを分離
- TitleDescriptionGenerator: タイトル・説明生成を分離
- ThumbnailGenerator: サムネイル生成を分離
- SubtitleProcessor: 字幕処理・音声読み上げを分離

AutoEditor は全体のオーケストレーション（実行制御）のみを担当。
"""

from __future__ import annotations

from splat_replay.application.interfaces.thumbnail_design import (
    ThumbnailAssetsPort,
)

import asyncio
import datetime
import hashlib
import json
from pathlib import Path
from threading import Event
from typing import List

from splat_replay.application.interfaces import (
    ConfigPort,
    FileSystemPort,
    ImageSelector,
    LoggerPort,
    PathsPort,
    ThumbnailRuleImageResolverPort,
    SubtitleEditorPort,
    TextToSpeechPort,
    VideoAssetRepositoryPort,
    VideoEditorPort,
)
from splat_replay.application.services.common.progress import ProgressReporter
from splat_replay.application.interfaces.editing_timeline import (
    RecordedTimelineEditing,
)
from splat_replay.domain.models import VideoAsset
from splat_replay.domain.models.editing_timeline import Timeline

from .editing_state import EditingState
from .match_decoration import DecoratedGroup, MatchDecorationService
from .prepare_timeline import recording_asset_id
from .subtitle_processor import SubtitleProcessor
from .thumbnail_generator import ThumbnailGenerator
from .title_description_generator import TitleDescriptionGenerator
from .video_grouping_service import VideoGroupingService


class EditedCommitCleanupError(RuntimeError):
    """編集成果物確定後の元録画cleanupに失敗した。"""


SOURCE_RECORDINGS_METADATA_KEY = "splat_replay_source_recordings"
RETAINED_SOURCE_RECORDINGS_METADATA_KEY = (
    "splat_replay_retained_source_recordings"
)
_CLEANUP_RETRY_INTERVAL_SECONDS = 0.5
_CLEANUP_RETRY_COUNT = 20


class AutoEditor:
    """録画済み動画の編集を行うサービス（オーケストレーター）。"""

    match_decoration: MatchDecorationService | None = None
    _decorated: DecoratedGroup | None = None  # 編集中のグループの結果

    def __init__(
        self,
        logger: LoggerPort,
        config: ConfigPort,
        paths: PathsPort,
        video_editor: VideoEditorPort,
        subtitle_editor: SubtitleEditorPort,
        image_selector: ImageSelector,
        text_to_speech: TextToSpeechPort,
        rule_image_resolver: ThumbnailRuleImageResolverPort,
        repo: VideoAssetRepositoryPort,
        file_system: FileSystemPort,
        progress: ProgressReporter,
        thumbnail_assets: ThumbnailAssetsPort | None = None,
        timeline_editing: RecordedTimelineEditing | None = None,
        match_decoration: MatchDecorationService | None = None,
    ) -> None:
        self.repo = repo
        self.logger = logger
        self.config = config
        self.settings = config.get_video_edit_settings()
        self._keep_recordings_after_edit = False
        self.video_editor = video_editor
        self.progress = progress
        self._file_system = file_system
        self._cancelled: bool = False
        self._cancel_event = Event()
        self.timeline_editing = timeline_editing
        self.match_decoration = match_decoration
        self._decorating_total = 0
        self._decorating_done = 0
        self._undecorated: list[str] = []

        # Phase 9: 責務を分離したサービスを組み立てる
        self.grouping = VideoGroupingService(logger)
        self.title_generator = TitleDescriptionGenerator(
            logger, config, video_editor
        )
        self.thumbnail_generator = ThumbnailGenerator(
            logger,
            paths,
            image_selector,
            file_system,
            rule_image_resolver,
            thumbnail_assets,
        )
        self.subtitle_processor = SubtitleProcessor(
            logger,
            config,
            subtitle_editor,
            text_to_speech,
            video_editor,
            repo,
            file_system,
        )
        self._state = EditingState()

    def request_cancel(self) -> None:
        """実行中の編集処理へキャンセルを要求する。"""
        self._cancelled = True
        self._cancel_event.set()

    def reset_cancel(self) -> None:
        """新しい実行の開始前にキャンセル状態を初期化する。"""
        self._cancelled = False
        self._cancel_event.clear()

    def manual_recordings(self) -> set[Path]:
        return (
            self.timeline_editing.manual_recordings()
            if self.timeline_editing
            else set()
        )

    def _raise_if_cancelled(self) -> None:
        if self._cancelled:
            raise asyncio.CancelledError

    def _mark_cancelled(self, task_id: str) -> None:
        self.progress.finish(task_id, False, "自動編集をキャンセルしました")
        self.logger.info("自動編集をキャンセルしました")
        self._state = self._state.with_cancelled()

    async def _cleanup_uncommitted(self, target: Path) -> None:
        """commit 前の動画と sidecar だけを除去する。"""
        candidates = {target}
        candidates.update(
            target.with_suffix(suffix) for suffix in (".srt", ".png", ".json")
        )
        preview_base = self.repo.get_edited_dir() / target.name
        if not self._file_system.is_file(preview_base):
            candidates.update(
                preview_base.with_suffix(suffix)
                for suffix in (".srt", ".png", ".json")
            )
        for path in candidates:
            await asyncio.to_thread(
                self._file_system.unlink, path, missing_ok=True
            )

    def get_status(self) -> dict[str, object]:
        """現在の編集状態を取得する。

        Returns:
            状態辞書ー
            - phase: str - 処理フェーズ（idle/running/succeeded/failed/cancelled）
            - is_running: bool - 実行中かどうか
            - message: str - 状態メッセージ
            - progress: int - 進捗率（0-100）
            - current_item: str - 現在処理中のアイテム
        """
        return {
            "phase": self._state.phase,
            "is_running": self._state.is_running,
            "message": self._state.message,
            "progress": self._state.progress,
            "current_item": self._state.current_item,
        }

    async def execute(self) -> list[Path]:
        """編集を実行し、編集済み動画のパスリストを返す。"""
        self.settings = self.config.get_video_edit_settings()
        storage_settings = self.config.get_video_storage_settings()
        self._keep_recordings_after_edit = (
            storage_settings.keep_recordings_after_edit is True
        )
        manually_selected = self.manual_recordings()
        self.repo.complete_pending_recording_retention(
            excluded=frozenset(manually_selected)
        )
        self.logger.info("自動編集を開始します")
        self._state = self._state.with_running("編集処理を開始しています", 0)
        assets = [
            asset
            for asset in self.repo.list_recordings()
            if asset.video.resolve() not in manually_selected
        ]
        edited, recovered_source_names = await self._recover_committed_inputs(
            assets
        )
        assets = [
            asset
            for asset in assets
            if asset.video.name not in recovered_source_names
        ]
        groups = self.grouping.group_by_timeslot(assets)

        task_id = "auto_edit"
        items: list[str] = []
        clips_payload: list[dict[str, object]] = []
        committed_group_indexes: set[int] = set()

        for idx, (key, group) in enumerate(groups.items()):
            self._raise_if_cancelled()
            if not group:
                continue
            day, time_slot, match_name, rule_name = key
            label = f"{day.strftime('%m/%d')} {time_slot.strftime('%H')}時～ {match_name} {rule_name}"

            committed_target = (
                self.repo.get_edited_dir()
                / self._make_filename(
                    group, day, time_slot, match_name, rule_name
                ).name
            )
            if committed_target in self.repo.list_edited():
                committed_metadata = (
                    self.repo.get_edited_metadata(committed_target) or {}
                )
                retained_source_names = set(
                    self._parse_source_recording_names(
                        committed_metadata.get(
                            RETAINED_SOURCE_RECORDINGS_METADATA_KEY
                        )
                    )
                )
                self.logger.info(
                    "確定済み編集動画を検出したため元録画の保持・削除から再開します",
                    path=str(committed_target),
                )
                for asset in group:
                    await self._complete_recording_after_commit(
                        asset.video,
                        keep=(
                            asset.video.name in retained_source_names
                            or self._is_short_source(asset)
                        ),
                    )
                edited.append(committed_target)
                committed_group_indexes.add(idx)
                continue
            items.append(label)

            group_clips = []
            for asset in group:
                self._raise_if_cancelled()
                length = await self.video_editor.get_video_length(asset.video)
                self._raise_if_cancelled()
                duration_seconds = (
                    int(length) if (length is not None and length > 0) else 300
                )

                judgement = (
                    asset.metadata.judgement.value
                    if (asset.metadata and asset.metadata.judgement)
                    else "WIN"
                )

                stage_name = ""
                kill = 0
                death = 0
                special = 0
                gold_medals = 0
                silver_medals = 0
                if asset.metadata and asset.metadata.result:
                    res = asset.metadata.result
                    if hasattr(res, "stage") and res.stage:
                        stage_name = res.stage.value
                    if hasattr(res, "kill"):
                        kill = res.kill
                    if hasattr(res, "death"):
                        death = res.death
                    if hasattr(res, "special"):
                        special = res.special
                    if hasattr(res, "gold_medals"):
                        gold_medals = res.gold_medals
                    if hasattr(res, "silver_medals"):
                        silver_medals = res.silver_medals

                rate_info = None
                if asset.metadata and asset.metadata.rate:
                    rate = asset.metadata.rate
                    rate_info = {"type": rate.label, "value": str(rate)}

                video_id = f"recorded/{asset.video.name}"
                group_clips.append(
                    {
                        "video_id": video_id,
                        "duration_seconds": duration_seconds,
                        "judgement": judgement,
                        "stage_name": stage_name,
                        "kill": kill,
                        "death": death,
                        "special": special,
                        "gold_medals": gold_medals,
                        "silver_medals": silver_medals,
                        "rate": rate_info,
                    }
                )

            clips_payload.append(
                {
                    "group_index": len(items) - 1,
                    "date_label": f"{day.strftime('%m/%d')} {time_slot.strftime('%H:%M')}～",
                    "match_name": match_name,
                    "rule_name": rule_name,
                    "thumbnail_filename": self._make_filename(
                        group, day, time_slot, match_name, rule_name
                    )
                    .with_suffix(".png")
                    .name,
                    "video_assets": group_clips,
                }
            )

        self.progress.start_task(
            task_id, "自動編集", len(items), items=items, clips=clips_payload
        )

        total_groups = len(
            [
                group
                for idx, group in enumerate(groups.values())
                if group and idx not in committed_group_indexes
            ]
        )
        completed_groups = 0
        failures: list[str] = []
        self._decorating_done = 0
        self._decorating_total = sum(
            len(group)
            for idx, group in enumerate(groups.values())
            if idx not in committed_group_indexes
        )
        self._undecorated = []

        for idx, (key, group) in enumerate(groups.items()):
            if self._cancelled:
                self._mark_cancelled(task_id)
                return edited
            if not group:
                continue
            if idx in committed_group_indexes:
                continue
            day, time_slot, match_name, rule_name = key
            label = f"{day.strftime('%m/%d')} {time_slot.strftime('%H')}時～ {match_name} {rule_name}"

            # 進捗率を更新
            progress_percent = (
                int((completed_groups / total_groups) * 100)
                if total_groups > 0
                else 0
            )
            self._state = self._state.with_progress(progress_percent, label)

            # 現在処理中のアイテムを明示 (GUI のタスクリスト更新用)
            self.progress.item_stage(
                task_id,
                idx,
                "edit_group",
                "グループ編集",
                message=label,
            )

            target = self._make_filename(
                group, day, time_slot, match_name, rule_name
            )
            committed = False
            try:
                target, metadata = await self._edit(
                    idx, day, time_slot, match_name, rule_name, group
                )
                self._raise_if_cancelled()
                self.logger.info("動画編集を開始します", path=str(target))
                target = self.repo.save_edited(Path(target))
                committed = True
                if self._decorated and self.match_decoration:
                    await self.match_decoration.remember(self._decorated)
                retained_source_names = set(
                    self._parse_source_recording_names(
                        metadata.get(RETAINED_SOURCE_RECORDINGS_METADATA_KEY)
                    )
                )
                for asset in group:
                    keep = (
                        asset.video.name in retained_source_names
                        or self._is_short_source(asset)
                    )
                    self.logger.info(
                        "録画済み動画を保持します"
                        if keep
                        else "録画済み動画を削除します",
                        path=str(asset.video),
                    )
                    await self._complete_recording_after_commit(
                        asset.video, keep=keep
                    )
                # 保存ステップを通知し、全体の進捗を 1 進める
                self.progress.item_stage(
                    task_id,
                    idx,
                    "save",
                    "元録画の整理・編集済動画保存",
                    message=metadata.get("title") or target.name,
                )
                self.progress.advance(task_id)
                completed_groups += 1
                edited.append(target)
                if self._cancelled:
                    self._mark_cancelled(task_id)
                    return edited
            except asyncio.CancelledError:
                if not committed:
                    await self._cleanup_uncommitted(target)
                self._mark_cancelled(task_id)
                return edited
            except Exception as e:
                self.logger.error(
                    "Video edit failed",
                    group_label=label,
                    error=str(e),
                    error_type=type(e).__name__,
                    exc_info=True,
                )
                # 失敗したグループをスキップして次へ
                self.progress.advance(task_id)
                if isinstance(e, EditedCommitCleanupError):
                    self.progress.finish(
                        task_id,
                        False,
                        "編集成果物確定後の元録画の保持・削除に失敗しました",
                    )
                    self._state = self._state.with_failed(str(e))
                    raise
                failures.append(f"{label}: {e}")
                continue

        notice = self._undecorated_notice()
        if self._cancelled:
            self._mark_cancelled(task_id)
        elif failures:
            message = "自動編集に失敗しました: " + "; ".join(failures)
            self.progress.finish(task_id, False, message, notice=notice)
            self._state = self._state.with_failed(message)
            raise RuntimeError(message)
        else:
            self.progress.finish(
                task_id, True, "自動編集を完了しました", notice=notice
            )
            self._state = self._state.with_succeeded("編集完了")
        self.logger.info("自動編集を完了しました", edited=edited)
        return edited

    async def _decorate(
        self, idx: int, group: List[VideoAsset]
    ) -> DecoratedGroup | None:
        """試合に演出を付ける。設定がオフか、素材が無ければ何もしない。"""
        service = self.match_decoration
        if (
            service is None
            or not self.settings.decorate_matches
            or not service.is_available()
        ):
            return None
        total, before = self._decorating_total, self._decorating_done

        def on_match(index: int) -> None:
            self.progress.item_stage(
                "auto_edit",
                idx,
                "decorate",
                "演出",
                message=f"{before + index + 1} / {total}試合",
            )

        decorated = await service.decorate_group(
            group,
            on_match,
            self._cancel_event,
            joins_in_place=(
                not self._uses_composition()
                and self.settings.volume_multiplier == 1.0
            ),
        )
        self._decorating_done += len(group)
        self._undecorated += [
            self._match_label(asset)
            for asset in group
            if asset.video in decorated.undecorated
        ]
        self._raise_if_cancelled()
        return decorated

    def _undecorated_notice(self) -> str | None:
        """演出を付けられなかった試合の案内。無ければ None。"""
        if not self._undecorated:
            return None
        return "演出を付けられなかった試合: " + "、".join(self._undecorated)

    @staticmethod
    def _match_label(asset: VideoAsset) -> str:
        """「12/16 21:34 ゴンズイ地区」。分からなければファイル名。"""
        metadata = asset.metadata
        if metadata is None or metadata.started_at is None:
            return asset.video.stem
        stage = getattr(metadata.result, "stage", None)
        time = metadata.started_at.strftime("%m/%d %H:%M")
        return f"{time} {stage.value}" if stage else time

    async def _edit(
        self,
        idx: int,
        day: datetime.date,
        time_slot: datetime.time,
        match_name: str,
        rule_name: str,
        group: List[VideoAsset],
    ) -> tuple[Path, dict[str, str]]:
        """1つのグループを編集する。"""
        target = self._make_filename(
            group, day, time_slot, match_name, rule_name
        )
        task_id = "auto_edit"
        timeline: Timeline | None = None
        metadata: dict[str, str] = {}
        try:
            decorated = self._decorated = await self._decorate(idx, group)
            self._raise_if_cancelled()
            if self._uses_composition():
                timeline = await self._render_composition(
                    idx, target, group, decorated
                )
            else:
                metadata = await self._prepare_metadata(group, day, time_slot)
                self._retain_undecorated(metadata, group, decorated)
                await self._write_joined(
                    idx, target, group, decorated, metadata
                )
        finally:
            if self.match_decoration:
                await self.match_decoration.discard()
        self._raise_if_cancelled()
        # 実況の声と重なるので、演出を付けた動画では字幕を読み上げない
        read_aloud = not (decorated and decorated.sources)

        if timeline is None:
            if read_aloud and self.settings.speech.enabled:
                self._report_stage(idx, "subtitle", "字幕編集")
            await self.subtitle_processor.create_and_embed(
                target,
                group,
                read_aloud=read_aloud,
                cancel_check=lambda: self._cancelled,
            )
        else:
            metadata = await self._finish_composition(
                idx,
                target,
                group,
                decorated,
                timeline,
                (day, time_slot),
                read_aloud=read_aloud,
            )
        self._raise_if_cancelled()

        # 音量調整
        if self.settings.volume_multiplier != 1.0:
            self.progress.item_stage(
                task_id,
                idx,
                "volume",
                "音量調整",
                message=f"x{self.settings.volume_multiplier}",
            )
            await self._change_volume(target, self.settings.volume_multiplier)
            self._raise_if_cancelled()

        return target, metadata

    async def _finish_composition(
        self,
        idx: int,
        target: Path,
        group: List[VideoAsset],
        decorated: DecoratedGroup | None,
        timeline: Timeline,
        slot: tuple[datetime.date, datetime.time],
        *,
        read_aloud: bool,
    ) -> dict[str, str]:
        """構成どおりに書き出した動画へ、字幕・題名・サムネイルを入れる。"""
        self._report_stage(idx, "subtitle", "字幕編集")
        await self.subtitle_processor.embed_timeline_captions(
            target,
            timeline,
            read_aloud=read_aloud,
            cancel_check=lambda: self._cancelled,
        )
        self._raise_if_cancelled()
        self._report_stage(idx, "metadata", "メタデータ編集")
        first_frames: dict[str, int] = {}
        for track in timeline.tracks:
            for clip in sorted(
                track.clips, key=lambda entry: entry.start_frame
            ):
                if clip.asset_id is not None:
                    first_frames.setdefault(clip.asset_id, clip.start_frame)
        relevant = sorted(
            (
                asset
                for asset in group
                if recording_asset_id(asset) in first_frames
            ),
            key=lambda asset: first_frames[recording_asset_id(asset)],
        )
        metadata = await self._prepare_metadata(
            relevant,
            *slot,
            chapter_starts={
                asset.video: first_frames[recording_asset_id(asset)]
                / timeline.fps
                for asset in relevant
            },
        )
        self._retain_undecorated(metadata, group, decorated)
        self._raise_if_cancelled()
        self._report_stage(
            idx,
            "thumbnail",
            "サムネイル編集",
            message="サムネイル画像を生成中",
        )
        await self._save_thumbnail(target, group, idx, metadata)
        return metadata

    def _report_stage(
        self, idx: int, key: str, label: str, message: str | None = None
    ) -> None:
        self.progress.item_stage("auto_edit", idx, key, label, message=message)

    def _uses_composition(self) -> bool:
        return bool(
            self.timeline_editing
            and self.settings.composition.uses_composition
        )

    def _retain_undecorated(
        self,
        metadata: dict[str, str],
        group: List[VideoAsset],
        decorated: DecoratedGroup | None,
    ) -> None:
        """演出なしの試合は、後で付け直せるように元録画を残す。"""
        if not decorated or not decorated.undecorated:
            return
        retained = {
            *self._retained_source_recording_names(group),
            *(video.name for video in decorated.undecorated),
        }
        metadata[RETAINED_SOURCE_RECORDINGS_METADATA_KEY] = json.dumps(
            sorted(retained), ensure_ascii=False
        )

    def _report_joining(self, idx: int, count: int) -> None:
        self.progress.item_stage(
            "auto_edit",
            idx,
            "concat",
            "動画結合",
            message=f"{count}本の動画を結合",
        )

    async def _render_composition(
        self,
        idx: int,
        target: Path,
        group: List[VideoAsset],
        decorated: DecoratedGroup | None,
    ) -> Timeline:
        """構成の設定どおりに1本へ書き出し、その並びを返す。"""
        assert self.timeline_editing is not None
        self._report_joining(idx, len(group))
        return await self.timeline_editing.render_recorded_group(
            group,
            self.settings.composition,
            target,
            self._cancel_event,
            decorated.sources if decorated else {},
        )

    def _make_filename(
        self,
        group: List[VideoAsset],
        day: datetime.date,
        time_slot: datetime.time,
        match_name: str,
        rule_name: str,
    ) -> Path:
        """編集後のファイル名を生成する。"""
        ext = group[0].video.suffix
        if self._uses_composition():
            ext = ".mp4"
        source_identity = "\n".join(self._source_recording_names(group))
        source_id = hashlib.sha256(
            source_identity.encode("utf-8")
        ).hexdigest()[:12]
        filename = (
            f"{day.strftime('%Y%m%d')}_{time_slot.strftime('%H')}_"
            f"{match_name}_{rule_name}_{source_id}{ext}"
        )
        target = group[0].video.with_name(filename)
        return target

    async def _recover_committed_inputs(
        self, assets: List[VideoAsset]
    ) -> tuple[list[Path], set[str]]:
        """commit済み成果物のmanifestから未完了cleanupを再開する。"""
        assets_by_name = {asset.video.name: asset for asset in assets}
        recovered: list[Path] = []
        recovered_source_names: set[str] = set()

        for committed in self.repo.list_edited():
            metadata = self.repo.get_edited_metadata(committed) or {}
            source_names = self._parse_source_recording_names(
                metadata.get(SOURCE_RECORDINGS_METADATA_KEY)
            )
            retained_source_names = set(
                self._parse_source_recording_names(
                    metadata.get(RETAINED_SOURCE_RECORDINGS_METADATA_KEY)
                )
            )
            pending_names = [
                name for name in source_names if name in assets_by_name
            ]
            if not pending_names:
                continue

            self.logger.info(
                "編集成果物manifestを検出したため元録画の保持・削除から再開します",
                path=str(committed),
                source_count=len(pending_names),
            )
            for source_name in pending_names:
                asset = assets_by_name[source_name]
                source = asset.video
                await self._complete_recording_after_commit(
                    source,
                    keep=(
                        source_name in retained_source_names
                        or self._is_short_source(asset)
                    ),
                )
                recovered_source_names.add(source_name)
            recovered.append(committed)

        return recovered, recovered_source_names

    async def _complete_recording_after_commit(
        self, video: Path, *, keep: bool
    ) -> None:
        """commit後の元録画を保持または削除する。"""
        for retry_index in range(_CLEANUP_RETRY_COUNT + 1):
            try:
                if keep:
                    self.repo.retain_recording(video)
                    return
                if self.repo.delete_recording(video):
                    return
                raise EditedCommitCleanupError(
                    f"録画済み動画を保持または削除できませんでした: {video}"
                )
            except PermissionError as exc:
                if (
                    getattr(exc, "winerror", None) != 32
                    or retry_index == _CLEANUP_RETRY_COUNT
                ):
                    raise EditedCommitCleanupError(
                        f"録画済み動画を保持または削除できませんでした: {video}"
                    ) from exc
                if retry_index == 0:
                    self.logger.warning(
                        "元録画が使用中のため保持・削除を再試行します",
                        path=str(video),
                        timeout_seconds=(
                            _CLEANUP_RETRY_INTERVAL_SECONDS
                            * _CLEANUP_RETRY_COUNT
                        ),
                    )
                await asyncio.sleep(_CLEANUP_RETRY_INTERVAL_SECONDS)
            except (OSError, RuntimeError) as exc:
                raise EditedCommitCleanupError(
                    f"録画済み動画を保持または削除できませんでした: {video}"
                ) from exc

    def _retained_source_recording_names(
        self, group: List[VideoAsset]
    ) -> list[str]:
        """保持設定またはショート素材保全対象の元録画名を返す。"""
        return sorted(
            asset.video.name
            for asset in group
            if self._keep_recordings_after_edit or self._is_short_source(asset)
        )

    @staticmethod
    def _is_short_source(asset: VideoAsset) -> bool:
        """Switch動画保存通知を含む録画はショート素材として保全する。"""
        return bool(
            asset.metadata and asset.metadata.switch_capture_elapsed_seconds
        )

    @staticmethod
    def _source_recording_names(group: List[VideoAsset]) -> list[str]:
        """保存先の移動後も安定する入力録画識別子を返す。"""
        return sorted(asset.video.name for asset in group)

    @staticmethod
    def _parse_source_recording_names(value: str | None) -> list[str]:
        if value is None:
            return []
        try:
            decoded = json.loads(value)
        except (TypeError, json.JSONDecodeError):
            return []
        if not isinstance(decoded, list) or not all(
            isinstance(item, str) for item in decoded
        ):
            return []
        return decoded

    async def _write_joined(
        self,
        idx: int,
        target: Path,
        group: List[VideoAsset],
        decorated: DecoratedGroup | None,
        metadata: dict[str, str],
    ) -> None:
        """動画をつなぎ、題名などとサムネイルも一度に入れる。

        破損した動画ファイルは自動的にスキップされる。書き直しを重ねると
        完成品と同じ大きさの空きが余分に要るので、書き出しは1回にする。
        """
        thumbnail = await self._create_thumbnail(group)
        self._report_joining(idx, len(group))
        # 有効な動画ファイルのみをフィルタリング
        valid_videos = []
        for asset in group:
            self._raise_if_cancelled()
            length = await self.video_editor.get_video_length(asset.video)
            self._raise_if_cancelled()
            if length is None or length <= 0:
                self.logger.warning(
                    "Invalid video file skipped during merge",
                    video=str(asset.video),
                )
                continue
            valid_videos.append(
                decorated.source_of(asset.video) if decorated else asset.video
            )

        if not valid_videos:
            raise ValueError("No valid video files to merge")

        # 進捗画面が完成サムネイルを読めるよう、先に置いておく
        saved_preview = thumbnail is not None and await asyncio.to_thread(
            self.repo.save_edited_thumbnail,
            self.repo.get_edited_dir() / target.name,
            thumbnail,
        )
        self._raise_if_cancelled()
        joined = False

        def on_progress(percent: float, message: str | None) -> None:
            """1回の書き出しを、前半は結合、後半はサムネイルの進み具合にする。"""
            nonlocal joined
            if percent < 50:
                self.progress.item_stage(
                    "auto_edit",
                    idx,
                    "concat",
                    "動画結合",
                    message=message or f"{len(valid_videos)}本の動画を結合中",
                    progress_percent=percent * 2,
                )
                return
            if not joined:
                joined = True
                self._report_stage(idx, "subtitle", "字幕編集")
                self._report_stage(idx, "metadata", "メタデータ編集")
            self._report_thumbnail(
                idx,
                (percent - 50) * 2,
                "メタデータ・サムネイルを埋め込み中",
            )

        await self.video_editor.merge(
            valid_videos,
            target,
            metadata=metadata,
            thumbnail=thumbnail,
            # 元録画は含めない。演出入りの途中ファイルだけを消してよい
            disposable=set(decorated.sources.values()) if decorated else (),
            on_progress=on_progress,
            cancel_check=lambda: self._cancelled,
        )
        on_progress(100.0, None)
        await self._save_metadata_sidecar(target, metadata)
        if thumbnail is not None and not saved_preview:
            await asyncio.to_thread(
                self.repo.save_edited_thumbnail, target, thumbnail
            )

    async def _prepare_metadata(
        self,
        group: List[VideoAsset],
        day: datetime.date,
        time_slot: datetime.time,
        *,
        chapter_starts: dict[Path, float] | None = None,
    ) -> dict[str, str]:
        """動画に埋め込むメタデータを作成する。"""
        if chapter_starts is None:
            title, description = await self.title_generator.generate(
                group, day, time_slot
            )
        else:
            title, description = await self.title_generator.generate(
                group, day, time_slot, chapter_starts=chapter_starts
            )
        self._raise_if_cancelled()
        self.logger.info("タイトル編集", title=title)
        self.logger.debug("説明編集", description=description)

        metadata = {
            "title": title,
            "description": description,
            SOURCE_RECORDINGS_METADATA_KEY: json.dumps(
                self._source_recording_names(group),
                ensure_ascii=False,
            ),
            RETAINED_SOURCE_RECORDINGS_METADATA_KEY: json.dumps(
                self._retained_source_recording_names(group),
                ensure_ascii=False,
            ),
        }

        return metadata

    async def _save_thumbnail(
        self,
        target: Path,
        group: List[VideoAsset],
        idx: int,
        metadata: dict[str, str],
    ) -> None:
        """サムネイルを作成し、メタデータと一緒に動画へ保存する。"""
        thumb_data = await self._create_thumbnail(group)
        if thumb_data is None:
            await self.video_editor.embed_metadata(
                target,
                metadata,
                cancel_check=lambda: self._cancelled,
            )
            self._raise_if_cancelled()
            await self._save_metadata_sidecar(target, metadata)
            return

        saved_preview = await asyncio.to_thread(
            self.repo.save_edited_thumbnail,
            self.repo.get_edited_dir() / target.name,
            thumb_data,
        )
        if saved_preview:
            self._report_thumbnail(idx, 0.0, None)

        def on_progress(percent: float, message: str | None) -> None:
            self._report_thumbnail(
                idx, percent, message or "メタデータ・サムネイルを埋め込み中"
            )

        await self.video_editor.embed_metadata_and_thumbnail(
            target,
            metadata,
            thumb_data,
            on_progress=on_progress,
            cancel_check=lambda: self._cancelled,
        )
        self._raise_if_cancelled()
        await self._save_metadata_sidecar(target, metadata)
        if not saved_preview:
            await asyncio.to_thread(
                self.repo.save_edited_thumbnail, target, thumb_data
            )

    async def _create_thumbnail(self, group: List[VideoAsset]) -> bytes | None:
        """サムネイル画像を作る。作れなければ None。"""
        if self._decorated and self._decorated.thumbnail:
            return self._decorated.thumbnail.image
        thumb = await asyncio.to_thread(self.thumbnail_generator.create, group)
        self._raise_if_cancelled()
        if not thumb or not self._file_system.is_file(thumb):
            self.logger.warning("Thumbnail generation failed")
            return None
        try:
            return await asyncio.to_thread(self._file_system.read_bytes, thumb)
        finally:
            # 一時ファイルを削除
            await asyncio.to_thread(
                self._file_system.unlink, thumb, missing_ok=True
            )

    def _report_thumbnail(
        self, idx: int, percent: float, message: str | None
    ) -> None:
        self.progress.item_stage(
            "auto_edit",
            idx,
            "thumbnail",
            "サムネイル編集",
            message=message,
            progress_percent=percent,
        )

    async def _save_metadata_sidecar(
        self, target: Path, metadata: dict[str, str]
    ) -> None:
        """メタデータをリポジトリ経由で保存する。"""
        saved = await asyncio.to_thread(
            self.repo.save_edited_metadata_dict, target, metadata
        )
        if not saved:
            raise RuntimeError(
                f"編集済み動画のメタデータを保存できませんでした: {target}"
            )

    async def _change_volume(self, target: Path, multiplier: float) -> None:
        """動画の音量を調整する。"""
        if multiplier == 1.0:
            return
        await self.video_editor.change_volume(
            target,
            multiplier,
            cancel_check=lambda: self._cancelled,
        )
